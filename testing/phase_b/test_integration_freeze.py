from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from admission import admission
from register import file_sha

from integration_freeze import verify_integration


class IntegrationFreezeTests(unittest.TestCase):
    def setUp(self):
        self.plan = {"arm": "B", "host": "spring-jpa", "engine": "postgresql"}
        self.images = {role: role + "@sha256:" + "1" * 64 for role in ("gateway", "user", "tweet", "interaction")}
        provider, driver = "2" * 64, "3" * 64
        self.freeze = {"source_commit": "a" * 40, "comparison_deployment": {**self.plan, "images": dict(self.images)},
                       "published_candidate": {"commit": "b" * 40, "release": "https://github.com/example/provider/releases/tag/v1",
                           "coordinates": {"test:provider:1.0": provider}, "driver_coordinates": {"postgresql": {"test:driver": driver}}},
                       "adapter": "synthetic-adapter", "required_operations": ["profile-read"], "roles": {}}
        for role in self.images:
            self.freeze["roles"][role] = {"role": role, "host": "spring-jpa", "engine": "postgresql",
                 "libraries": {"BOOT-INF/lib/provider-1.0.jar": provider, "BOOT-INF/lib/driver-2.0.jar": driver}}

    def test_adapter_and_direct_have_distinct_qualified_images(self):
        verify_integration(self.plan, self.images, self.freeze)
        direct = {**self.plan, "arm": "C"}
        with self.assertRaisesRegex(ValueError, "different arm"):
            verify_integration(direct, self.images, self.freeze)
        self.freeze["comparison_deployment"]["arm"] = "C"
        verify_integration(direct, self.images, self.freeze)
        with self.assertRaisesRegex(ValueError, "four service images"):
            verify_integration(direct, {**self.images, "tweet": self.images["user"]}, self.freeze)

    def test_published_commit_can_identify_a_checksummed_candidate(self):
        candidate = self.freeze["published_candidate"]
        del candidate["release"]
        base = "https://github.com/example/provider/"
        candidate["source_url"] = base + "commit/" + candidate["commit"]
        verify_integration(self.plan, self.images, self.freeze)
        for ref in ("tree/main", "commit/" + "f" * 40):
            candidate["source_url"] = base + ref
            with self.assertRaisesRegex(ValueError, "matching published commit"):
                verify_integration(self.plan, self.images, self.freeze)

    def test_missing_duplicate_and_different_bytes_block_the_comparison(self):
        for change in ("missing", "duplicate", "mismatched"):
            freeze = deepcopy(self.freeze)
            libs = freeze["roles"]["tweet"]["libraries"]
            if change == "missing":
                del libs["BOOT-INF/lib/provider-1.0.jar"]
            elif change == "duplicate":
                libs["lib/test.provider-1.0.jar"] = "2" * 64
            else:
                libs["BOOT-INF/lib/driver-2.0.jar"] = "4" * 64
            with self.assertRaises(ValueError):
                verify_integration(self.plan, self.images, freeze)

    def test_unpublished_or_untraced_build_cannot_replace_the_stock_provider(self):
        with self.assertRaisesRegex(ValueError, "frozen integration build"):
            verify_integration(self.plan, self.images, None)
        for field in ("adapter", "required_operations"):
            with self.assertRaisesRegex(ValueError, "traced"):
                verify_integration(self.plan, self.images, {**self.freeze, field: None})
        self.freeze["published_candidate"]["release"] = "https://github.com/example/provider"
        with self.assertRaisesRegex(ValueError, "versioned GitHub release"):
            verify_integration(self.plan, self.images, self.freeze)

    def test_rejects_an_extra_version_even_when_the_selected_bytes_match(self):
        for arm in ("B", "C"):
            for extra in ("BOOT-INF/lib/provider-1.1.jar", "lib/test.provider-2.0.Final.jar"):
                with self.subTest(arm=arm, extra=extra):
                    freeze = deepcopy(self.freeze)
                    freeze["comparison_deployment"]["arm"] = arm
                    freeze["roles"]["tweet"]["libraries"][extra] = "4" * 64
                    with self.assertRaisesRegex(ValueError, "exactly one"):
                        verify_integration({**self.plan, "arm": arm}, self.images, freeze)

    def test_resume_accepts_a_commit_without_a_release_and_rechecks_it(self):
        self.plan.update(arm="C", instances_per_role=1, database_topology="primary", read_routing="primary")
        self.freeze["comparison_deployment"]["arm"] = "C"
        candidate = self.freeze["published_candidate"]
        del candidate["release"]
        candidate["source_url"] = "https://github.com/example/provider/commit/" + candidate["commit"]
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            evidence = root / "proof.json"
            evidence.write_text(json.dumps({"server": {}, "comparison_bytes": {
                **candidate["coordinates"], **candidate["driver_coordinates"]["postgresql"]}}))
            self.freeze["correctness"] = dict.fromkeys(
                ("gateway", "workload-launchers", "owner", "ordering", "rollback", "revision-race",
                 "sql-reconciliation", "isolation", "background-jobs"), file_sha(evidence))
            live = {"source_commit": self.freeze["source_commit"], "application_images": self.images,
                    "roles": {r: {"package": r, "tree": r, "runtime": evidence.name} for r in self.images},
                    "correctness": {k: {"file": evidence.name, "sha256": h}
                                    for k, h in self.freeze["correctness"].items()}}
            with patch("admission.verify", side_effect=lambda *args, **kw: self.freeze["roles"][args[4]]), \
                    patch("admission.observe_profile"):
                self.assertEqual(admission(root, self.plan, self.freeze, live)["source_commit"], live["source_commit"])
                with self.assertRaisesRegex(ValueError, "identity is absent"):
                    admission(root, self.plan, {**self.freeze, "published_candidate": None}, live)
                candidate["source_url"] += "0"
                with self.assertRaisesRegex(ValueError, "matching published commit"):
                    admission(root, self.plan, self.freeze, live)

    def test_driver_version_and_bytes_must_both_match(self):
        candidate = self.freeze["published_candidate"]
        candidate["driver_coordinates"]["postgresql"] = {"test:driver:2.0": "3" * 64}
        libs = self.freeze["roles"]["user"]["libraries"]
        libs["lib/driver-helper-1.0.jar"] = "5" * 64
        verify_integration(self.plan, self.images, self.freeze)
        libs["lib/driver-1.0.jar"] = libs["BOOT-INF/lib/driver-2.0.jar"]
        with self.assertRaisesRegex(ValueError, "exactly one"):
            verify_integration(self.plan, self.images, self.freeze)
        del libs["BOOT-INF/lib/driver-2.0.jar"]
        with self.assertRaisesRegex(ValueError, "exactly one"):
            verify_integration(self.plan, self.images, self.freeze)

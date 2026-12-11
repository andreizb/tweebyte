from copy import deepcopy
import unittest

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

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import database_platform as platform
from register import file_sha
from website_evidence import batch_receipts, coverage
from website_matrix import run_case


class NativeDatabasePlatformTest(unittest.TestCase):
    def test_daemon_architecture_rejects_an_emulated_x86_database_before_startup(self):
        with patch.object(platform, "docker", return_value="linux/arm64 29.9.3") as docker:
            with self.assertRaisesRegex(ValueError, "observed linux/arm64"):
                platform.require_host("linux/amd64")
            self.assertEqual(docker.call_count, 1)

    def test_matrix_refuses_resume_on_another_platform_before_reusing_evidence(self):
        with tempfile.TemporaryDirectory() as work:
            target = Path(work) / "sqlserver-case"
            target.mkdir()
            receipt = target / "receipt.json"
            receipt.write_text('{"cucumber":{"passed":true}}')
            matrix = {"scope": {"docker_server_platform": "linux/amd64"}, "cases": {"case": ["check", "--out", str(target)]}}
            with patch.object(platform, "docker", return_value="linux/arm64 29.9.3"), patch("website_matrix.reusable") as reuse:
                with self.assertRaisesRegex(ValueError, "observed linux/arm64"):
                    run_case(matrix, "case", True)
                reuse.assert_not_called()
            self.assertEqual(list(target.iterdir()), [receipt])

    def test_batch_verification_reopens_the_successful_retry_and_its_recorded_identity(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            receipt = root / "case-attempt-2" / "receipt.json"
            receipt.parent.mkdir()
            receipt.write_text(json.dumps({"host": "entity-manager", "engine": "sqlserver", "caller_requested": "virtual"}))
            case = "entity-manager-sqlserver-virtual"
            other = "entity-manager-sqlserver-platform"
            run = {"application_commit": "app", "cucumber_commit": "suite", "fixture_id": "fixture"}
            matrix = {**run, "cases": {case: [], other: []}}
            row = {"status": "passed", "receipt": str(receipt), "sha256": file_sha(receipt)}
            path = root / "batch.json"
            path.write_text(json.dumps({**run, "cases": {case: row, other: {"status": "failed"}}}))
            self.assertEqual(batch_receipts(matrix, path), [receipt])
            path.write_text(json.dumps({**run, "fixture_id": "another", "cases": {case: row}}))
            with self.assertRaisesRegex(ValueError, "fixture differs"):
                batch_receipts(matrix, path)
            path.write_text(json.dumps({**run, "cases": {other: row}}))
            with self.assertRaisesRegex(ValueError, "another website case"):
                batch_receipts(matrix, path)
            path.write_text(json.dumps({**run, "cases": {case: {**row, "sha256": "changed"}}}))
            with self.assertRaisesRegex(ValueError, "checksum differs"):
                batch_receipts(matrix, path)

    def test_strict_qualification_requires_at_least_one_applicable_pass(self):
        matrix = {"cucumber_commit": "suite", "cucumber_tree": "tree", "cases": {},
                  "unavailable": [{"case": "jooq-sqlserver-reactive", "reason": "dialect unavailable"}]}
        with patch("website_evidence.source_tree", return_value="tree"):
            with self.assertRaisesRegex(ValueError, "requires passing evidence"):
                coverage(matrix, [], "full-suites")
            self.assertEqual(coverage(matrix, [], "available")[0]["status"], "unavailable")

    def test_receipt_binds_the_host_guest_and_database_identity(self):
        container = "a" * 64
        image_id = "sha256:" + "b" * 64
        image = "example/database@" + image_id
        responses = ["linux/amd64 29.9.3", f"{container} {image} {image_id}", "Linux x86_64"]
        with tempfile.TemporaryDirectory() as work, patch.object(platform, "docker", side_effect=responses):
            directory = Path(work)
            required = "linux/amd64"
            witness = platform.capture(directory, required, image, container)
            state = {"container": container, "Status": "running", "ExitCode": 0, "OOMKilled": False}
            receipt = {"native_database_platform": witness, "db_image": image, "database_at_teardown": state}
            path = directory / platform.FILENAME
            platform.verify(directory, receipt, required)
            with self.assertRaisesRegex(ValueError, "did not remain running"):
                platform.verify(directory, {**receipt, "database_at_teardown": {**state, "Status": "exited", "ExitCode": 139}}, required)
            original = path.read_text()
            path.write_text(original + "\n")
            with self.assertRaisesRegex(ValueError, "changed native"):
                platform.verify(directory, receipt, required)
            for field, key, value in (("docker_server", "platform", "linux/arm64"), ("database", "uname", "Linux aarch64"),
                                      ("database", "container", "c" * 64), ("database", "image", "other@" + image_id)):
                with self.subTest(field=field, key=key):
                    modified = json.loads(original)
                    modified[field][key] = value
                    path.write_text(json.dumps(modified))
                    witness["sha256"] = file_sha(path)
                    with self.assertRaisesRegex(ValueError, "both match"):
                        platform.verify(directory, receipt, required)
            with self.assertRaisesRegex(ValueError, "missing or changed"):
                platform.verify(directory, {}, required)

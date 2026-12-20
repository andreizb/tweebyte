"""Offline tests for Maven POM export and same-run archive restoration."""

import contextlib
import importlib.util
import io
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


SCRIPT = Path(__file__).with_name("maven-pom-cache.py")
spec = importlib.util.spec_from_file_location("maven_pom_cache", SCRIPT)
cache = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = cache
spec.loader.exec_module(cache)

POM = "org/example/demo/1.2.3/demo-1.2.3.pom"
BODY = b"<project><modelVersion>4.0.0</modelVersion></project>"


def make_artifacts(root, contents=None):
    """Create all required same-run artifact directories with a valid POM each."""
    contents = contents or {}
    for artifact_name in cache.EXPECTED:
        directory = root / artifact_name
        directory.mkdir(parents=True, exist_ok=True)
        archive_path = directory / "maven-poms.zip"
        entries = contents.get(artifact_name, {POM: BODY})
        with ZipFile(archive_path, "w", compression=ZIP_DEFLATED) as archive:
            for name, data in entries.items():
                archive.writestr(name, data)
    return root


class MavenPomCacheTests(unittest.TestCase):
    def test_valid_coordinate_is_accepted(self):
        cache.validate_name(POM)

    def test_invalid_coordinates_are_rejected(self):
        for name in (
            "org/example/../demo/1.0/demo-1.0.pom",
            "org/example/demo/1.0/other-1.0.pom",
            "org/example/demo/1.0/demo-1.0.xml",
            "org/example/demo/1.0/demo:1.0.pom",
            "/org/example/demo/1.0/demo-1.0.pom",
            "org/example/demo/1.0/demo-1.0.pom/extra",
            "org/" + "x" * 1020 + "/demo/1.0/demo-1.0.pom",
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                cache.validate_name(name)

    def test_export_poms_archives_only_regular_valid_poms(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repository = root / "repository"
            artifact = repository / POM
            artifact.parent.mkdir(parents=True)
            artifact.write_bytes(BODY)
            (artifact.parent / "not-a-pom.txt").write_text("ignored")
            symlink = repository / "org/example/demo/1.2.3/demo-1.2.3-link.pom"
            try:
                symlink.symlink_to(artifact)
            except OSError:
                self.skipTest("symlinks are unavailable")

            archive_path = root / "export.zip"
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                cache.export_poms(repository, archive_path)
            with ZipFile(archive_path) as archive:
                self.assertEqual([POM], archive.namelist())
                self.assertEqual(BODY, archive.read(POM))
            self.assertIn("Collected 1 Maven POMs", output.getvalue())

    def test_export_rejects_empty_or_oversized_repository(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            empty = root / "empty"
            empty.mkdir()
            with self.assertRaisesRegex(ValueError, "No Maven POM"):
                cache.export_poms(empty, root / "empty.zip")

            repository = root / "large"
            path = repository / POM
            path.parent.mkdir(parents=True)
            path.write_bytes(BODY)
            with patch.object(cache, "MAX_FILE", 5):
                with self.assertRaisesRegex(ValueError, "transfer limits"):
                    cache.export_poms(repository, root / "large.zip")

    def test_export_rejects_invalid_coordinate_and_archive_total_limit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            invalid = root / "invalid"
            path = invalid / "org/example/demo/1.0/wrong-1.0.pom"
            path.parent.mkdir(parents=True)
            path.write_bytes(BODY)
            with self.assertRaisesRegex(ValueError, "Invalid Maven POM"):
                cache.export_poms(invalid, root / "invalid.zip")

            repository = root / "large-total"
            path = repository / POM
            path.parent.mkdir(parents=True)
            path.write_bytes(BODY)
            with patch.object(cache, "MAX_ARCHIVE", 5):
                with self.assertRaisesRegex(ValueError, "transfer limits"):
                    cache.export_poms(repository, root / "total.zip")

    def test_restore_merges_identical_artifacts_without_overwriting_and_reports_count(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifacts = make_artifacts(root / "artifacts")
            repository = root / "repo"
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                cache.restore_poms(artifacts, repository)
            self.assertEqual(BODY, (repository / POM).read_bytes())
            self.assertEqual(1, len(list(repository.rglob("*.pom"))))
            self.assertIn("Restored 1 distinct Maven POMs", output.getvalue())

            # Re-restoring identical content is explicitly allowed and remains idempotent.
            cache.restore_poms(artifacts, repository)
            self.assertEqual(BODY, (repository / POM).read_bytes())

    def test_restore_requires_exact_artifact_set_and_regular_archive_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifacts = root / "artifacts"
            artifacts.mkdir()
            (artifacts / next(iter(cache.EXPECTED))).mkdir()
            with self.assertRaisesRegex(ValueError, "Incomplete same-run"):
                cache.restore_poms(artifacts, root / "repo")

            complete = make_artifacts(root / "complete")
            extra = complete / "maven-poms-extra"
            extra.mkdir()
            with self.assertRaisesRegex(ValueError, "Incomplete same-run"):
                cache.restore_poms(complete, root / "repo2")

            extra.rmdir()
            first = complete / next(iter(cache.EXPECTED))
            (first / "maven-poms.zip").unlink()
            (first / "maven-poms.zip").symlink_to(root / "missing.zip")
            with self.assertRaisesRegex(ValueError, "Missing or oversized"):
                cache.restore_poms(complete, root / "repo3")

    def test_restore_rejects_empty_zip_and_oversized_archive(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifacts = make_artifacts(root / "artifacts")
            first = artifacts / next(iter(cache.EXPECTED)) / "maven-poms.zip"
            with ZipFile(first, "w"):
                pass
            with self.assertRaisesRegex(ValueError, "Empty or oversized"):
                cache.restore_poms(artifacts, root / "repo")

            artifacts = make_artifacts(root / "artifacts2")
            with patch.object(cache, "MAX_ARCHIVE", 1):
                with self.assertRaisesRegex(ValueError, "Missing or oversized"):
                    cache.restore_poms(artifacts, root / "repo2")

    def test_restore_rejects_unsafe_zip_paths_and_entries(self):
        unsafe_entries = [
            ("../escape/1.0/escape-1.0.pom", BODY, None),
            ("org/example/demo/1.2.3/empty-1.2.3.pom", b"", None),
            ("org/example/demo/1.2.3/link-1.2.3.pom", BODY, stat.S_IFLNK | 0o777),
            ("org/example/demo/1.2.3/demo-1.2.3.pom", b"x" * (cache.MAX_FILE + 1), None),
        ]
        for name, data, mode in unsafe_entries:
            with self.subTest(name=name, size=len(data), mode=mode), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                artifacts = make_artifacts(root / "artifacts")
                first = artifacts / next(iter(cache.EXPECTED)) / "maven-poms.zip"
                with ZipFile(first, "w") as archive:
                    info = ZipInfo(name)
                    if mode is not None:
                        info.external_attr = mode << 16
                    archive.writestr(info, data)
                with self.assertRaises(ValueError):
                    cache.restore_poms(artifacts, root / "repo")

    def test_restore_rejects_nul_names_when_archive_preserves_them(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifacts = make_artifacts(root / "artifacts")
            first = artifacts / next(iter(cache.EXPECTED)) / "maven-poms.zip"
            with ZipFile(first, "w") as archive:
                info = ZipInfo("org/example/demo/1.2.3/demo-1.2.3.pom\x00ignored")
                archive.writestr(info, BODY)
            with ZipFile(first) as archive:
                if archive.infolist()[0].orig_filename == archive.infolist()[0].filename:
                    self.skipTest("this Python zipfile version truncates before preserving the NUL")
            with self.assertRaisesRegex(ValueError, "NUL"):
                cache.restore_poms(artifacts, root / "repo")

    def test_restore_rejects_conflicts_and_allows_matching_existing_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            names = sorted(cache.EXPECTED)
            contents = {name: {POM: BODY} for name in names}
            contents[names[-1]] = {POM: b"different"}
            artifacts = make_artifacts(root / "artifacts", contents)
            with self.assertRaisesRegex(ValueError, "Conflicting Maven POM artifacts"):
                cache.restore_poms(artifacts, root / "repo")

            artifacts = make_artifacts(root / "artifacts2")
            repository = root / "repo2"
            existing = repository / POM
            existing.parent.mkdir(parents=True)
            existing.write_bytes(BODY)
            cache.restore_poms(artifacts, repository)
            self.assertEqual(BODY, existing.read_bytes())

    def test_restore_rejects_destination_symlinks_and_union_limit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifacts = make_artifacts(root / "artifacts")
            repository = root / "repo"
            outside = root / "outside"
            outside.mkdir()
            link_parent = repository / "org/example"
            link_parent.parent.mkdir(parents=True)
            try:
                link_parent.symlink_to(outside, target_is_directory=True)
            except OSError:
                self.skipTest("symlinks are unavailable")
            with self.assertRaisesRegex(ValueError, "symlink"):
                cache.restore_poms(artifacts, repository)

            artifacts = make_artifacts(root / "artifacts2")
            with patch.object(cache, "MAX_UNION", 1):
                with self.assertRaisesRegex(ValueError, "Combined Maven POM"):
                    cache.restore_poms(artifacts, root / "repo2")

    def test_restore_rejects_too_many_entries_and_uncompressed_archive_size(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            contents = {next(iter(cache.EXPECTED)): {POM: BODY,
                                                      "org/example/other/1.0/other-1.0.pom": BODY}}
            artifacts = make_artifacts(root / "artifacts", contents)
            with patch.object(cache, "MAX_ENTRIES", 1):
                with self.assertRaisesRegex(ValueError, "Empty or oversized"):
                    cache.restore_poms(artifacts, root / "repo")

            repeated = b"x" * 5_000
            artifacts = make_artifacts(root / "artifacts2", {name: {POM: repeated}
                                                               for name in cache.EXPECTED})
            with patch.object(cache, "MAX_ARCHIVE", 1_000):
                with self.assertRaisesRegex(ValueError, "Uncompressed Maven metadata archive"):
                    cache.restore_poms(artifacts, root / "repo2")

    def test_cli_dispatches_export_and_rejects_unknown_operation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repository = root / "repository"
            path = repository / POM
            path.parent.mkdir(parents=True)
            path.write_bytes(BODY)
            archive = root / "export.zip"
            with patch.object(sys, "argv", [str(SCRIPT), "export", str(repository), str(archive)]):
                cache.main()
            self.assertTrue(archive.is_file())
            with patch.object(sys, "argv", [str(SCRIPT), "unknown", str(repository), str(archive)]):
                with self.assertRaises(SystemExit) as error:
                    cache.main()
            self.assertEqual(2, error.exception.code)


if __name__ == "__main__":
    unittest.main()

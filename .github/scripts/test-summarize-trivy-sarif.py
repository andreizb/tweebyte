"""Tests for the safe Trivy SARIF summary helper."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).with_name("summarize-trivy-sarif.py")
SPEC = importlib.util.spec_from_file_location("summarize_trivy_sarif", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
summarizer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(summarizer)


def finding(rule_id: str = "CVE-2025-12345", *, message: object = None) -> dict:
    result = {
        "ruleId": rule_id,
        "level": "error",
        "locations": [
            {
                "physicalLocation": {
                    "artifactLocation": {"uri": "pom.xml"},
                    "region": {"startLine": 17, "startColumn": 4, "endLine": 17},
                }
            }
        ],
    }
    if message is not None:
        result["message"] = {"text": message}
    return result


def document(results: list[dict] | None = None) -> dict:
    return {
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "Trivy",
                        "version": "0.synthetic",
                        "rules": [
                            {
                                "id": "CVE-2025-12345",
                                "shortDescription": {"text": "Synthetic advisory title"},
                                "properties": {"security-severity": "7.5"},
                            },
                            {
                                "id": "GHSA-abcd-efgh-ijkl",
                                "shortDescription": {"text": "Synthetic GHSA title"},
                                "properties": {"security-severity": 5.0},
                            },
                        ],
                    }
                },
                "results": results or [],
            }
        ],
    }


class MavenDependencyTests(unittest.TestCase):
    def test_extracts_only_validated_cve_coordinates_and_version(self) -> None:
        result = finding(
            message=(
                "Package: org.example:sample-library\n"
                "Installed Version: 1.2.3-rc1\n"
                "Vulnerability CVE-2025-12345\n"
                "Arbitrary description containing synthetic-sensitive-text"
            )
        )
        self.assertEqual(
            summarizer.maven_dependency(result, "CVE-2025-12345"),
            {"package": "org.example:sample-library", "installedVersion": "1.2.3-rc1"},
        )

    def test_extracts_valid_ghsa_record(self) -> None:
        result = finding(
            "GHSA-abcd-efgh-ijkl",
            message=(
                "Package: com.example:lib_name\n"
                "Installed Version: 2.0+build.1\n"
                "Vulnerability GHSA-abcd-efgh-ijkl\n"
            ),
        )
        self.assertEqual(
            summarizer.maven_dependency(result, "GHSA-abcd-efgh-ijkl"),
            {"package": "com.example:lib_name", "installedVersion": "2.0+build.1"},
        )

    def test_withholds_fields_for_non_advisory_or_mismatched_identifier(self) -> None:
        message = (
            "Package: org.example:library\n"
            "Installed Version: 1.0.0\n"
            "Vulnerability CVE-2025-12345\n"
        )
        for identifier in ("arbitrary-rule", "CVE-2025-12345-extra", "GHSA-too-short"):
            with self.subTest(identifier=identifier):
                self.assertEqual(summarizer.maven_dependency(finding(message=message), identifier), {})
        self.assertEqual(summarizer.maven_dependency(finding(message=message), "CVE-2025-99999"), {})

    def test_withholds_malformed_or_non_text_maven_messages(self) -> None:
        valid_id = "CVE-2025-12345"
        invalid_messages = (
            None,
            123,
            "Synthetic scanner explanation without the exact Maven record structure",
            "Package: org.example:bad coordinate!\nInstalled Version: 1.0\nVulnerability CVE-2025-12345\n",
            "Package: org.example:library\nInstalled Version: latest\nVulnerability CVE-2025-12345\n",
            "Package: org.example:library\nInstalled Version: " + "1" * 70 + "\nVulnerability CVE-2025-12345\n",
            "prefix\nPackage: org.example:library\nInstalled Version: 1.0\nVulnerability CVE-2025-12345\n",
        )
        for message in invalid_messages:
            with self.subTest(message=repr(message)[:50]):
                self.assertEqual(summarizer.maven_dependency(finding(message=message), valid_id), {})


class LocationAndSummaryTests(unittest.TestCase):
    def test_keeps_source_path_and_integer_region_only(self) -> None:
        result = finding()
        result["locations"].extend(
            [
                {"physicalLocation": {"artifactLocation": {"uri": "src/App.java"}, "region": {"startLine": "9"}}},
                {"physicalLocation": {"artifactLocation": {}, "region": {"startLine": 0}}},
                {},
            ]
        )
        self.assertEqual(
            summarizer.finding_locations(result),
            [
                {"uri": "pom.xml", "startLine": 17, "startColumn": 4, "endLine": 17},
                {"uri": "src/App.java"},
                {"startLine": 0},
            ],
        )

    def test_summary_has_only_allowed_fields_and_typed_metadata(self) -> None:
        private_text = "synthetic-secret-like-value"
        result = finding(
            message=(
                "Package: org.example:library\n"
                "Installed Version: 1.4.0\n"
                "Vulnerability CVE-2025-12345\n"
                + private_text
            )
        )
        result["message"]["markdown"] = private_text
        result["properties"] = {"secret": private_text}
        result["codeFlows"] = [{"secret": private_text}]
        result["fixes"] = [{"description": {"text": private_text}}]
        result["relatedLocations"] = [{"message": {"text": private_text}}]
        result["attachments"] = [{"description": {"text": private_text}}]
        doc = document([result, {"level": "warning"}, {"ruleId": 4}])
        doc["runs"].append({"tool": {"driver": {}}, "results": []})

        summary = summarizer.summarize(doc)
        self.assertEqual(summary["sourceFormat"], "SARIF 2.1.0")
        first_run = summary["runs"][0]
        self.assertEqual(first_run["tool"], "Trivy")
        self.assertEqual(first_run["toolVersion"], "0.synthetic")
        self.assertEqual(len(first_run["findings"]), 1)
        safe_finding = first_run["findings"][0]
        self.assertEqual(safe_finding["ruleId"], "CVE-2025-12345")
        self.assertEqual(safe_finding["level"], "error")
        self.assertEqual(safe_finding["title"], "Synthetic advisory title")
        self.assertEqual(safe_finding["securitySeverity"], "7.5")
        self.assertEqual(safe_finding["package"], "org.example:library")
        self.assertEqual(safe_finding["installedVersion"], "1.4.0")
        serialized = json.dumps(summary)
        self.assertNotIn(private_text, serialized)
        self.assertEqual(summary["runs"][1], {"tool": "unknown", "toolVersion": None, "findings": []})

    def test_summary_omits_untyped_title_and_severity(self) -> None:
        result = finding("CVE-2025-12345")
        doc = document([result])
        rule = doc["runs"][0]["tool"]["driver"]["rules"][0]
        rule["shortDescription"]["text"] = None
        rule["properties"]["security-severity"] = []
        summary = summarizer.summarize(doc)["runs"][0]["findings"][0]
        self.assertNotIn("title", summary)
        self.assertNotIn("securitySeverity", summary)
        self.assertNotIn("package", summary)


class CommandLineTests(unittest.TestCase):
    def run_cli(self, *args: str) -> tuple[int, str]:
        stderr = io.StringIO()
        with patch.object(sys, "argv", [str(SCRIPT), *args]), redirect_stderr(stderr):
            status = summarizer.main()
        return status, stderr.getvalue()

    def test_valid_cli_reads_and_writes_requested_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_dir = root / "input-dir"
            output_dir = root / "nested" / "output-dir"
            source_dir.mkdir()
            output_dir.mkdir(parents=True)
            source = source_dir / "scan.sarif"
            destination = output_dir / "summary.json"
            source.write_text(json.dumps(document([finding()])), encoding="utf-8")

            status, stderr = self.run_cli(str(source), str(destination))

            self.assertEqual(status, 0, stderr)
            self.assertEqual(stderr, "")
            result = json.loads(destination.read_text(encoding="utf-8"))
            self.assertEqual(result["runs"][0]["findings"][0]["title"], "Synthetic advisory title")

    def test_cli_reports_usage_and_file_or_json_errors(self) -> None:
        for args in ((), ("one", "two", "three")):
            with self.subTest(args=args):
                status, stderr = self.run_cli(*args)
                self.assertEqual(status, 2)
                self.assertIn("usage:", stderr)

        with tempfile.TemporaryDirectory() as temp_dir:
            missing = Path(temp_dir) / "missing.sarif"
            status, stderr = self.run_cli(str(missing), str(Path(temp_dir) / "out.json"))
            self.assertEqual(status, 1)
            self.assertIn("unable to read Trivy SARIF:", stderr)

            invalid_json = Path(temp_dir) / "invalid.sarif"
            invalid_json.write_text("{not-json", encoding="utf-8")
            status, stderr = self.run_cli(str(invalid_json), str(Path(temp_dir) / "out.json"))
            self.assertEqual(status, 1)
            self.assertIn("unable to read Trivy SARIF:", stderr)

    def test_cli_rejects_wrong_format_and_missing_runs_list(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            input_file = Path(temp_dir) / "input.json"
            output_file = Path(temp_dir) / "output.json"
            for value in ({"version": "2.0.0", "runs": []}, {"version": "2.1.0", "runs": {}}):
                with self.subTest(value=value):
                    input_file.write_text(json.dumps(value), encoding="utf-8")
                    status, stderr = self.run_cli(str(input_file), str(output_file))
                    self.assertEqual(status, 1)
                    self.assertIn("input is not SARIF 2.1.0", stderr)
                    self.assertFalse(output_file.exists())


if __name__ == "__main__":
    unittest.main()

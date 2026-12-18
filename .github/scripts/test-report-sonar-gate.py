"""Offline unit tests for the Sonar gate reporter's validation and output paths."""

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, call, patch
from urllib.error import HTTPError, URLError


SCRIPT = Path(__file__).with_name("report-sonar-gate.py")
spec = importlib.util.spec_from_file_location("report_sonar_gate", SCRIPT)
report = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = report
spec.loader.exec_module(report)


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.read_size = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, size=-1):
        self.read_size = size
        return self.payload


class SonarGateReportTests(unittest.TestCase):
    def capture_main(self, api_responses, report_text="ceTaskId=task_123\n", environment=None):
        output = io.StringIO()
        report_file = Mock(read_text=Mock(return_value=report_text))
        env = {"SONAR_TOKEN": "test-token", "SONAR_PULL_REQUEST": "67"}
        env.update(environment or {})
        with patch.object(report, "REPORT", report_file), \
                patch.dict("os.environ", env, clear=True), \
                patch.object(report, "api", side_effect=api_responses) as api_call, \
                contextlib.redirect_stdout(output):
            report.main()
        return output.getvalue(), api_call

    def test_main_reports_gate_and_uses_each_supported_diagnostic(self):
        task = {"task": {"analysisId": "analysis_456", "componentKey": "andreizb_tweebyte"}}
        gate = {"projectStatus": {"conditions": [
            {"status": "ERROR", "metricKey": "new_coverage", "actualValue": "8.7", "errorThreshold": "80"},
            {"status": "ERROR", "metricKey": "new_security_rating", "actualValue": "3", "errorThreshold": "1"},
            {"status": "OK", "metricKey": "new_coverage", "actualValue": "90", "errorThreshold": "80"},
        ]}}
        issues = {"issues": [{"component": "andreizb_tweebyte:backend/src/test/FooTest.java",
                               "rule": "java:S5960", "line": 19}]}
        measures = {"components": [{"path": "backend/src/main/java/Foo.java", "measures": [
            {"metric": "new_uncovered_lines", "period": {"value": "3"}},
            {"metric": "new_lines_to_cover", "period": {"value": "10"}},
        ]}]}

        output, api_call = self.capture_main([task, gate, issues, measures])

        self.assertIn("Sonar gate failed on new_coverage (actual 8.7, limit 80)", output)
        self.assertIn("Sonar gate failed on new_security_rating (actual 3, limit 1)", output)
        self.assertIn("java:S5960 at backend/src/test/FooTest.java:19", output)
        self.assertIn("backend/src/main/java/Foo.java (3 of 10)", output)
        self.assertEqual([call("api/ce/task", {"id": "task_123"}, "test-token"),
                          call("api/qualitygates/project_status", {"analysisId": "analysis_456"}, "test-token"),
                          call("api/issues/search", unittest.mock.ANY, "test-token"),
                          call("api/measures/component_tree", unittest.mock.ANY, "test-token")],
                         api_call.call_args_list)

    def test_main_ignores_non_error_and_malformed_gate_values(self):
        task = {"task": {"analysisId": "analysis_1", "componentKey": "safe_project"}}
        gate = {"projectStatus": {"conditions": [
            {"status": "OK", "metricKey": "new_coverage", "actualValue": "1", "errorThreshold": "2"},
            {"status": "ERROR", "metricKey": "bad metric", "actualValue": "1", "errorThreshold": "2"},
            {"status": "ERROR", "metricKey": "new_security_rating", "actualValue": "1\nLEAK", "errorThreshold": "2"},
            {"status": "ERROR", "metricKey": "new_coverage", "actualValue": "9.1", "errorThreshold": "80"},
        ]}}
        output, api_call = self.capture_main([task, gate, {"components": []}])
        self.assertIn("Sonar gate failed on new_coverage (actual 9.1, limit 80)", output)
        self.assertNotIn("LEAK", output)
        self.assertEqual(3, api_call.call_count)

    def test_main_does_not_disclose_http_error_response(self):
        error = HTTPError("https://sonarcloud.io/api/ce/task", 403, "denied", None,
                          io.BytesIO(b"private response test-token"))
        output, api_call = self.capture_main([error])
        self.assertIn("HTTP 403", output)
        self.assertNotIn("private response", output)
        self.assertNotIn("test-token", output)
        self.assertEqual(1, api_call.call_count)

    def test_main_handles_missing_or_invalid_task_metadata_without_api_calls(self):
        for report_text in ("no task id\n", "ceTaskId=invalid/id\n"):
            with self.subTest(report_text=report_text):
                output, api_call = self.capture_main([], report_text)
                self.assertEqual("Sonar gate condition values are unavailable for this analysis.\n", output)
                api_call.assert_not_called()

    def test_main_handles_missing_token_and_malformed_response_safely(self):
        output = io.StringIO()
        report_file = Mock(read_text=Mock(return_value="ceTaskId=task_1\n"))
        with patch.object(report, "REPORT", report_file), patch.dict("os.environ", {}, clear=True), \
                patch.object(report, "api") as api_call, contextlib.redirect_stdout(output):
            report.main()
        self.assertIn("values are unavailable", output.getvalue())
        api_call.assert_not_called()

        output, _ = self.capture_main([{"unexpected": {}}])
        self.assertEqual("Sonar gate condition values are unavailable for this analysis.\n", output)

    def test_main_skips_per_file_diagnostics_for_invalid_project_or_pull_request(self):
        task = {"task": {"analysisId": "analysis_1", "componentKey": "bad project!"}}
        gate = {"projectStatus": {"conditions": [
            {"status": "ERROR", "metricKey": "new_coverage", "actualValue": "1", "errorThreshold": "80"},
        ]}}
        output, api_call = self.capture_main([task, gate])
        self.assertIn("new_coverage", output)
        self.assertEqual(2, api_call.call_count)

        task["task"]["componentKey"] = "good_project"
        output, api_call = self.capture_main([task, gate], environment={"SONAR_PULL_REQUEST": "0"})
        self.assertEqual(2, api_call.call_count)

    def test_per_file_http_and_parse_errors_are_safe(self):
        task = {"task": {"analysisId": "analysis_1", "componentKey": "safe_project"}}
        gate = {"projectStatus": {"conditions": [
            {"status": "ERROR", "metricKey": "new_security_rating", "actualValue": "3", "errorThreshold": "1"},
            {"status": "ERROR", "metricKey": "new_coverage", "actualValue": "1", "errorThreshold": "80"},
        ]}}
        forbidden = HTTPError("url", 403, "secret details", None, io.BytesIO(b"private"))
        output, _ = self.capture_main([task, gate, forbidden, ValueError("private parsing detail")])
        self.assertIn("per-file diagnostics are unavailable (HTTP 403)", output)
        self.assertIn("per-file diagnostics are unavailable for this analysis", output)
        self.assertNotIn("private", output)

    def test_issue_diagnostics_allow_only_safe_identifiers_and_locations(self):
        payload = {"issues": [
            {"component": "project:path/to/Test.java", "rule": "java:S5960", "line": 8},
            {"component": "project:path/with space/Test.java", "rule": "java:S5960", "line": 9},
            {"component": "project:path/Test.java", "rule": "java:S5960", "line": "9"},
            {"component": "project:path/Test.java", "rule": "broken", "line": 10},
            {"component": "project:path/Test.java\nLEAK", "rule": "java:S5960", "line": 11},
        ]}
        output = io.StringIO()
        with patch.object(report, "api", return_value=payload):
            with contextlib.redirect_stdout(output):
                report.report_issues("project", "12", "secret-token")
        self.assertEqual("Sonar new reliability/security finding java:S5960 at path/to/Test.java:8\n",
                         output.getvalue())
        self.assertNotIn("secret-token", output.getvalue())

    def test_uncovered_diagnostics_support_both_measure_shapes_and_validate_paths(self):
        payload = {"components": [
            {"path": "src/Main.java", "measures": [
                {"metric": "new_uncovered_lines", "period": {"value": "2"}},
                {"metric": "new_lines_to_cover", "period": {"value": "7"}},
            ]},
            {"path": "src/Old.java", "measures": [
                {"metric": "new_uncovered_lines", "periods": [{"value": "1"}]},
                {"metric": "new_lines_to_cover", "value": "4"},
            ]},
            {"path": "src/covered.java", "measures": [
                {"metric": "new_uncovered_lines", "value": "0"},
                {"metric": "new_lines_to_cover", "value": "4"},
            ]},
            {"path": "bad path.java", "measures": [
                {"metric": "new_uncovered_lines", "value": "1"},
                {"metric": "new_lines_to_cover", "value": "4"},
            ]},
            {"path": "src/unsafe.java\nLEAK", "measures": [
                {"metric": "new_uncovered_lines", "value": "1"},
                {"metric": "new_lines_to_cover", "value": "4"},
            ]},
        ]}
        output = io.StringIO()
        with patch.object(report, "api", return_value=payload):
            with contextlib.redirect_stdout(output):
                report.report_uncovered_files("project", "12", "secret")
        self.assertEqual("Sonar new uncovered lines in src/Main.java (2 of 7)\n"
                         "Sonar new uncovered lines in src/Old.java (1 of 4)\n", output.getvalue())
        self.assertNotIn("LEAK", output.getvalue())
        self.assertNotIn("secret", output.getvalue())

    def test_api_encodes_query_sets_bearer_and_caps_response_read(self):
        response = FakeResponse(b'{"safe":true}')
        opener = Mock()
        opener.open.return_value = response
        with patch.object(report, "build_opener", return_value=opener) as build_opener:
            result = report.api("api/issues/search", {"component": "a b", "pr": "67"}, "token-value")
        self.assertEqual({"safe": True}, result)
        build_opener.assert_called_once()
        handlers = build_opener.call_args.args
        self.assertEqual(1, len(handlers))
        self.assertEqual(report.NoRedirect, handlers[0])
        request = opener.open.call_args.args[0]
        self.assertIn("component=a+b", request.full_url)
        self.assertIn("pr=67", request.full_url)
        self.assertEqual("Bearer token-value", request.get_header("Authorization"))
        self.assertEqual(15, opener.open.call_args.kwargs["timeout"])
        self.assertEqual(1_048_576, response.read_size)

    def test_redirect_handler_refuses_redirects(self):
        handler = report.NoRedirect()
        request = Mock()
        self.assertIsNone(handler.redirect_request(request, None, 302, "redirect", {}, "https://elsewhere"))


if __name__ == "__main__":
    unittest.main()

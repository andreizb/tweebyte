#!/usr/bin/env python3
"""Report failed gate conditions and their locations with the existing job token."""

import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

SONAR = "https://sonarcloud.io"
REPORT = Path("testing-results/sonar/report-task.txt")
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,160}")
MEASURE = re.compile(r"[A-Za-z0-9_.+-]{1,80}")
FILE = re.compile(r"[A-Za-z0-9_/.-]{1,512}")
RULE = re.compile(r"[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def api(path, params, token):
    url = f"{SONAR}/{path}?{urlencode(params)}"
    request = Request(url, headers={"Authorization": f"Bearer {token}"})
    with build_opener(NoRedirect).open(request, timeout=15) as response:
        return json.loads(response.read(1_048_576))


def report_issues(project, pr, token):
    payload = api("api/issues/search", {
        "componentKeys": project, "pullRequest": pr, "inNewCodePeriod": "true",
        "resolved": "false", "impactSoftwareQualities": "RELIABILITY,SECURITY", "ps": 40,
    }, token)
    for issue in payload["issues"]:
        component = issue.get("component", "").removeprefix(f"{project}:")
        rule = issue.get("rule", "")
        line = issue.get("line", 0)
        if FILE.fullmatch(component) and RULE.fullmatch(rule) and isinstance(line, int):
            print(f"Sonar new reliability/security finding {rule} at {component}:{line}")


def report_uncovered_files(project, pr, token):
    payload = api("api/measures/component_tree", {
        "component": project, "pullRequest": pr, "metricKeys": "new_uncovered_lines,new_lines_to_cover",
        "strategy": "leaves", "qualifiers": "FIL", "s": "metricPeriod", "metricSort": "new_uncovered_lines",
        "metricPeriodSort": 1, "asc": "false", "ps": 20,
    }, token)
    for component in payload["components"]:
        path = component.get("path", "")
        measures = {measure["metric"]: (measure.get("period") or next(iter(measure.get("periods", [])), {}))
                    .get("value", measure.get("value", ""))
                    for measure in component["measures"]}
        uncovered = measures.get("new_uncovered_lines", "")
        lines = measures.get("new_lines_to_cover", "")
        if FILE.fullmatch(path) and uncovered.isdecimal() and lines.isdecimal() and int(uncovered) > 0:
            print(f"Sonar new uncovered lines in {path} ({uncovered} of {lines})")


def main():
    try:
        payload = REPORT.read_text(encoding="utf-8")
        task_id = next(line.split("=", 1)[1] for line in payload.splitlines() if line.startswith("ceTaskId="))
        if not IDENTIFIER.fullmatch(task_id):
            raise ValueError("Invalid scanner task identifier")
        token = os.environ["SONAR_TOKEN"]
        task = api("api/ce/task", {"id": task_id}, token)["task"]
        if not IDENTIFIER.fullmatch(task["analysisId"]):
            raise ValueError("Invalid scanner analysis identifier")
        gate = api("api/qualitygates/project_status", {"analysisId": task["analysisId"]}, token)["projectStatus"]
    except HTTPError as error:
        print(f"Sonar gate conditions are unavailable (HTTP {error.code}).")
        return
    except (OSError, URLError, ValueError, IndexError, KeyError, StopIteration):
        print("Sonar gate condition values are unavailable for this analysis.")
        return
    failed_metrics = set()
    for condition in gate["conditions"]:
        fields = [condition.get(field, "") for field in ("metricKey", "actualValue", "errorThreshold")]
        if condition["status"] == "ERROR" and all(isinstance(value, str) and MEASURE.fullmatch(value) for value in fields):
            print(f"Sonar gate failed on {fields[0]} (actual {fields[1]}, limit {fields[2]})")
            failed_metrics.add(fields[0])
    project = task.get("componentKey", "")
    pr = os.environ.get("SONAR_PULL_REQUEST", "")
    if IDENTIFIER.fullmatch(project) and re.fullmatch(r"[1-9][0-9]{0,9}", pr):
        queries = []
        if {"new_reliability_rating", "new_security_rating"} & failed_metrics:
            queries.append(report_issues)
        if "new_coverage" in failed_metrics:
            queries.append(report_uncovered_files)
        for query in queries:
            try:
                query(project, pr, token)
            except HTTPError as error:
                print(f"Sonar per-file diagnostics are unavailable (HTTP {error.code}).")
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                print("Sonar per-file diagnostics are unavailable for this analysis.")


if __name__ == "__main__":
    main()

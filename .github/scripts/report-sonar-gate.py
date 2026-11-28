#!/usr/bin/env python3
"""Report only failed gate metrics for this scan, using the job's existing token."""

import json
import os
from pathlib import Path
import re
import sys
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

SONAR = "https://sonarcloud.io"
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,160}")
MEASURE = re.compile(r"[A-Za-z0-9_.+-]{1,80}")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def api(path, key, value, token):
    if not IDENTIFIER.fullmatch(value):
        raise ValueError("Invalid scanner identifier")
    url = f"{SONAR}/{path}?{urlencode({key: value})}"
    request = Request(url, headers={"Authorization": f"Bearer {token}"})
    with build_opener(NoRedirect).open(request, timeout=15) as response:
        return json.loads(response.read(262_144))


def main():
    try:
        payload = Path(sys.argv[1]).read_text(encoding="utf-8")
        task_id = next(line.split("=", 1)[1] for line in payload.splitlines() if line.startswith("ceTaskId="))
        token = os.environ["SONAR_TOKEN"]
        task = api("api/ce/task", "id", task_id, token)["task"]
        gate = api("api/qualitygates/project_status", "analysisId", task["analysisId"], token)["projectStatus"]
    except (OSError, URLError, ValueError, IndexError, KeyError, StopIteration):
        print("Sonar gate condition values are unavailable for this analysis.")
        return
    for condition in gate["conditions"]:
        fields = [condition.get(field, "") for field in ("metricKey", "actualValue", "errorThreshold")]
        if condition["status"] == "ERROR" and all(isinstance(value, str) and MEASURE.fullmatch(value) for value in fields):
            print(f"Sonar gate failed on {fields[0]} (actual {fields[1]}, limit {fields[2]})")


if __name__ == "__main__":
    main()

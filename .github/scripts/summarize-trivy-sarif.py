#!/usr/bin/env python3
"""Create a safe, compact summary of Trivy SARIF findings for Actions artifacts.

The GitHub code-scanning upload retains the original SARIF. This summary keeps
finding IDs, severity, titles, source locations, and validated Maven versions.
It excludes arbitrary messages, snippets, and properties that could contain
secret values.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ADVISORY = re.compile(r"CVE-[0-9]{4}-[0-9]{4,}|GHSA-[a-z0-9-]{14}")
MAVEN_VERSION = re.compile(
    r"\APackage: (?P<package>[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+)\n"
    r"Installed Version: (?P<version>[0-9][A-Za-z0-9_.+-]{0,62})\n"
    r"Vulnerability (?P<rule>[A-Za-z0-9-]+)\n"
)


def maven_dependency(result: dict[str, Any], rule_id: str) -> dict[str, str]:
    message = result.get("message", {}).get("text")
    if not ADVISORY.fullmatch(rule_id) or not isinstance(message, str):
        return {}
    match = MAVEN_VERSION.match(message)
    if match and match["rule"] == rule_id:
        return {"package": match["package"], "installedVersion": match["version"]}
    return {}


def finding_locations(result: dict[str, Any]) -> list[dict[str, Any]]:
    locations: list[dict[str, Any]] = []
    for location in result.get("locations", []):
        physical = location.get("physicalLocation", {})
        artifact = physical.get("artifactLocation", {})
        region = physical.get("region", {})
        item: dict[str, Any] = {}
        uri = artifact.get("uri")
        if isinstance(uri, str):
            item["uri"] = uri
        for key in ("startLine", "startColumn", "endLine", "endColumn"):
            value = region.get(key)
            if isinstance(value, int):
                item[key] = value
        if item:
            locations.append(item)
    return locations


def summarize(document: dict[str, Any]) -> dict[str, Any]:
    runs: list[dict[str, Any]] = []
    for run in document.get("runs", []):
        driver = run.get("tool", {}).get("driver", {})
        rules = {
            rule.get("id"): rule
            for rule in driver.get("rules", [])
            if isinstance(rule.get("id"), str)
        }
        findings: list[dict[str, Any]] = []
        for result in run.get("results", []):
            rule_id = result.get("ruleId")
            if not isinstance(rule_id, str):
                continue
            rule = rules.get(rule_id, {})
            summary: dict[str, Any] = {
                "ruleId": rule_id,
                "level": result.get("level"),
                "locations": finding_locations(result),
            }
            short_description = rule.get("shortDescription", {}).get("text")
            if isinstance(short_description, str):
                summary["title"] = short_description
            security_severity = rule.get("properties", {}).get("security-severity")
            if isinstance(security_severity, (int, float, str)):
                summary["securitySeverity"] = security_severity
            # Extract only the typed Maven fields on known advisory records.
            summary.update(maven_dependency(result, rule_id))
            findings.append(summary)
        runs.append(
            {
                "tool": driver.get("name", "unknown"),
                "toolVersion": driver.get("version"),
                "findings": findings,
            }
        )
    return {"sourceFormat": "SARIF 2.1.0", "runs": runs}


def main() -> int:
    if len(sys.argv) != 3:
        print(f"usage: {Path(sys.argv[0]).name} INPUT.sarif OUTPUT.json", file=sys.stderr)
        return 2
    source, destination = map(Path, sys.argv[1:])
    try:
        document = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        print(f"unable to read Trivy SARIF: {error}", file=sys.stderr)
        return 1
    if document.get("version") != "2.1.0" or not isinstance(document.get("runs"), list):
        print("input is not SARIF 2.1.0", file=sys.stderr)
        return 1
    destination.write_text(json.dumps(summarize(document), indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

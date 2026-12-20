"""Discover the exact executable cases from a committed Cucumber suite without running its steps."""
import argparse
import csv
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile

from catalog import ROOT
from check_users import JDK
from register import file_sha


# Parser libraries and their API annotations already resolved by the functional-equivalence suite.
PARSER = {
    "io/cucumber/cucumber-gherkin": ("7.34.4", "c0f556c6636a7ea9cb724c87f678221c5fc0600a5760f4e80cb5484fcc7ac217"),
    "io/cucumber/cucumber-gherkin-messages": ("7.34.4", "c8ce778e3cecacd06cd906c7b42f8ec483ca1a1f49c1268bca7fcac3a754b9b5"),
    "io/cucumber/cucumber-plugin": ("7.34.4", "fc5019b0731dc8f905508c472f9dc0aba776b7354fa73712dad99e058f7eb33a"),
    "io/cucumber/gherkin": ("36.1.0", "6dc395ac9d8b1a0b1b86c26a8664626b3a50fd7464729029f6324b87f382b2b2"),
    "io/cucumber/messages": ("30.1.0", "287910c8ee20e4ffe832d4d321479ac56bc9ef4e945b34d5f8f07ea52d01b733"),
    "org/apiguardian/apiguardian-api": ("1.1.2", "b509448ac506d607319f182537f0b35d71007582ec741832a1f111e5b5b70b38"),
}


def discover(folder):
    cache = Path(os.environ.get("TWEEBYTE_MAVEN_CACHE", ROOT / "testing-results/phase-b-preparation/m2"))
    cmd = ["docker", "run", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp"]
    for path, (version, digest) in PARSER.items():
        lib = Path(path).name
        jar = cache / "repository" / path / version / f"{lib}-{version}.jar"
        if file_sha(jar) != digest:
            raise ValueError(f"{jar}: Cucumber parser bytes differ")
        cmd += ["--mount", f"type=bind,src={jar.resolve()},dst=/parser/{lib}.jar,readonly"]
    java = Path(__file__).with_name("DiscoverScenarios.java").resolve()
    cmd += ["--mount", f"type=bind,src={folder.resolve()},dst=/features,readonly",
            "--mount", f"type=bind,src={java},dst=/DiscoverScenarios.java,readonly",
            JDK, "java", "-cp", "/parser/*", "/DiscoverScenarios.java", "/features"]
    rows = subprocess.check_output(cmd, text=True)
    cases = {}
    for name, line, title in csv.reader(io.StringIO(rows)):
        selector = f"classpath:features/{name}:{int(line)}"
        by_selector = cases.setdefault(name, {})
        if selector in by_selector:
            raise ValueError(f"duplicate Cucumber source selector {selector}")
        by_selector[selector] = title
    return cases


def source_cases(commit):
    if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", commit):
        raise ValueError("the functional suite needs a full Git commit")
    tree = commit + ":testing/functional-equivalence/src/test/resources/features"
    archive = subprocess.check_output(["git", "-C", str(ROOT), "archive", tree])
    with tempfile.TemporaryDirectory() as work, tarfile.open(fileobj=io.BytesIO(archive)) as files:
        folder = Path(work)
        sources = {}
        for member in files:
            if member.isfile() and member.name.endswith(".feature"):
                files.extract(member, folder, filter="data")
                sources[member.name] = file_sha(folder / member.name)
        return sources, discover(folder)


def selection(suite, sources, cases, scenarios):
    selected = suite["features"]
    names = set(sources) if selected == ["all"] else set(selected)
    if (not names or not names <= sources.keys() or len(set(selected)) != len(selected)
            or suite["feature_sha256"] != {f: sources[f] for f in names}
            or {row["feature"] for row in scenarios} != names):
        raise ValueError("executed features differ from the selected files in the registered Git tree")
    expected = {(feature, selector, title) for feature in names for selector, title in cases.get(feature, {}).items()}
    executed = {(r["feature"], r["cucumber_selector"], r["scenario"]) for r in scenarios}
    if executed != expected or len(scenarios) != len(expected):
        raise ValueError(f"executed scenarios differ from the registered Git tree: "
                         f"{len(expected - executed)} missing, {len(executed - expected)} unexpected")
    return "full" if selected == ["all"] else "selected"


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--revision", required=True, help="full Git commit containing the functional suite")
    args = cli.parse_args()
    try:
        hashes, cases = source_cases(args.revision)
    except (OSError, ValueError, tarfile.TarError, subprocess.SubprocessError) as err:
        cli.error(str(err))
    out = csv.writer(sys.stdout)
    out.writerow(("feature", "feature_sha256", "cucumber_selector", "scenario"))
    for name, rows in sorted(cases.items()):
        for selector, title in rows.items():
            out.writerow((name, hashes[name], selector, title))

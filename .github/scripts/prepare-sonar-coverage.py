#!/usr/bin/env python3
"""Prepare repository-relative coverage and classpaths for the single Sonar project."""

from os.path import normpath
from pathlib import Path
import xml.etree.ElementTree as ET

STACKS = ("async", "reactive")
SERVICES = ("gateway", "user", "tweet", "interaction")
REACTIVE_PROVIDER_MODULES = (
    "sql-provider-spi",
    "sql-provider-spring",
    "quarkus-persistence",
    "micronaut-persistence",
    "hibernate-persistence",
)
TEST_PATTERNS = (
    "**/src/test/**",
    "frontend/src/**/*.spec.ts",
    "frontend/src/test-setup.ts",
    "frontend/e2e/**",
    "testing/**",
    ".github/scripts/test-*.py",
)


def compiled_sources(module, source_files):
    sources = {}
    status = module / "target/maven-status/maven-compiler-plugin/compile"
    for inputs in status.glob("*/inputFiles.lst"):
        for line in inputs.read_text().splitlines():
            path = source_files.get(normpath(Path.cwd() / line))
            if path is not None:
                sources.setdefault(path.name, set()).add(path)
    return sources


def java_coverage(modules, output):
    by_path = {}
    repo = Path.cwd().resolve()
    source_files = {str(repo / path): path for path in Path("backend").glob("**/src/*/java/**/*.java")
                    if path.is_file() and not path.is_symlink()}
    known_sources = set(source_files.values())
    for module in modules:
        report = module / "target/site/jacoco/jacoco.xml"
        compiled = compiled_sources(module, source_files)
        file_count = 0
        for package in ET.parse(report).getroot().findall("package"):
            for source in package.findall("sourcefile"):
                lines = source.findall("line")
                if not lines:
                    continue
                relative = Path(package.attrib["name"], source.attrib["name"])
                candidates = [p for p in compiled.get(relative.name, ()) if p.parts[-len(relative.parts):] == relative.parts]
                if len(candidates) > 1:
                    raise ValueError(f"Ambiguous JaCoCo source in {module}: {candidates}")
                path = candidates[0] if candidates else module / "src/main/java" / relative
                if path not in known_sources:
                    raise ValueError(f"JaCoCo source path not found: {path}")
                observed = by_path.setdefault(path, {})
                for line in lines:
                    n = line.attrib
                    number, hits = int(n["nr"]), int(n["cb"])
                    branches = int(n["mb"]) + hits
                    covered, previous, total = observed.get(number, (False, 0, branches))
                    if total != branches:
                        raise ValueError(f"Inconsistent branch count for {path}:{number}")
                    # The XML counts branches without identifying them. Use the best observed count.
                    observed[number] = (covered or int(n["ci"]) > 0, max(previous, hits), branches)
                file_count += 1
        if not file_count:
            raise ValueError(f"No Java coverage in {report}")
    coverage = ET.Element("coverage", version="1")
    for path, observed in by_path.items():
        file = ET.SubElement(coverage, "file", path=str(path))
        for number, (covered, hits, branches) in sorted(observed.items()):
            attrs = {"lineNumber": str(number), "covered": str(covered).lower()}
            if branches:
                attrs.update(branchesToCover=str(branches), coveredBranches=str(hits))
            ET.SubElement(file, "lineToCover", attrs)
    ET.ElementTree(coverage).write(output, encoding="utf-8", xml_declaration=True)


def frontend_coverage(report, output, repo):
    sources = 0
    with output.open("w", encoding="utf-8") as writer:
        for line in report.read_text(encoding="utf-8").splitlines():
            if line.startswith("SF:"):
                path = (repo / "frontend" / line[3:]).resolve()
                if not path.is_relative_to(repo / "frontend/src") or not path.is_file():
                    raise ValueError(f"Invalid frontend source path: {path}")
                sources += 1
                line = f"SF:{path.relative_to(repo).as_posix()}"
            writer.write(line + "\n")
    if not sources:
        raise ValueError(f"No frontend coverage in {report}")


def java_modules():
    modules = [Path("backend", stack, f"{service}-service") for stack in STACKS for service in SERVICES]
    modules.append(Path("backend/reactive/jooq-persistence"))
    modules.append(Path("backend/collections-cache"))
    modules.extend(Path("backend/reactive", module) for module in REACTIVE_PROVIDER_MODULES)
    return modules


def main():
    repo = Path.cwd()
    modules = java_modules()
    output = Path("testing-results/sonar")
    output.mkdir(parents=True, exist_ok=True)
    runtime = Path("testing-results/sonar-runtime")
    functional = sorted(report.parents[3] for report in runtime.glob("**/target/site/jacoco/jacoco.xml"))
    if runtime.is_dir() and not functional:
        raise ValueError("Missing functional coverage reports")
    java_coverage([*modules, *functional], output / "java.xml")
    frontend_coverage(Path("frontend/coverage/lcov.info"), output / "frontend.lcov", repo)

    classes = [module / "target/classes" for module in modules]
    tests = [module / "target/test-classes" for module in modules]
    if not all(directory.is_dir() for directory in classes + tests):
        raise ValueError("Backend bytecode missing after Maven verify")

    # Every service is an independent Maven build. Match exact resolved jars rather
    # than scanning Maven plugin dependencies or assuming an aggregate reactor.
    libraries = set()
    for module in modules:
        files = (module / "target/sonar-classpath.txt").read_text(encoding="utf-8").strip().split(":")
        if not files or not all(Path(file).is_file() and file.endswith(".jar") for file in files):
            raise ValueError(f"Incomplete Maven classpath for {module}")
        libraries.update(files)

    props = {
        "sonar.host.url": "https://sonarcloud.io",
        "sonar.organization": "andreizb",
        "sonar.projectKey": "andreizb_tweebyte",
        "sonar.sources": ".",
        "sonar.tests": ".",
        "sonar.test.inclusions": ",".join(TEST_PATTERNS),
        "sonar.java.binaries": ",".join(map(str, classes)),
        "sonar.java.test.binaries": ",".join(map(str, tests)),
        "sonar.java.libraries": ",".join(sorted(libraries)),
        "sonar.java.test.libraries": ",".join(sorted(libraries)),
        "sonar.coverageReportPaths": str(output / "java.xml"),
        "sonar.javascript.lcov.reportPaths": str(output / "frontend.lcov"),
        "sonar.python.coverage.reportPaths": str(output / "python.xml"),
    }
    (output / "scan.properties").write_text(
        "".join(f"{key}={value}\n" for key, value in props.items()), encoding="utf-8"
    )


if __name__ == "__main__":
    main()

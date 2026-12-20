"""Build and check the pipeline, or explicitly collect new measurements in fresh JVMs."""

import argparse
import csv
import os
import shutil
import subprocess
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent
BLOCK = [("R368", False), ("R368", True), ("R376", True),
         ("R376", False), ("AI107", False), ("AI107", True)]


def execute(*command, cwd, timeout=180):
    subprocess.run(command, cwd=cwd, check=True, timeout=timeout)


def resolve(build, profile, offline):
    path = build / f"{profile}.cp"
    flags = ["-o"] if offline else []
    execute("mvn", *flags, "-B", "-ntp", "-C", "-f", ROOT / "pom.xml", "-P", profile,
            "-DincludeScope=runtime", f"-Dmdep.outputFile={path}",
            "org.apache.maven.plugins:maven-dependency-plugin:3.8.1:build-classpath",
            cwd=build, timeout=600)
    jars = [Path(p) for p in path.read_text().strip().split(os.pathsep)]
    return {p.name: str(p) for p in jars}


def compile_harness(build, offline):
    tools = resolve(build, "tools", offline)
    reactor = resolve(build, "reactor-376", offline)
    spring = resolve(build, "client", offline)
    asm = tools["asm-9.9.1.jar"]
    shutil.copyfile(asm, build / "asm.jar")
    (build / "manifest.mf").write_text("Premain-Class: Delivery\nClass-Path: asm.jar\n")
    src = ROOT / "src"
    execute("javac", "--release", "21", "-cp", asm, "-d", "agent", src / "Delivery.java", cwd=build)
    execute("jar", "--create", "--file", "delivery.jar", "--manifest", "manifest.mf",
            "-C", "agent", ".", cwd=build)
    common = str(build / "common")
    streams = "reactive-streams-1.0.4.jar"
    paths = {
        "R368": os.pathsep.join([common, tools["reactor-core-3.6.8.jar"], tools[streams]]),
        "R376": os.pathsep.join([common, reactor["reactor-core-3.7.6.jar"], reactor[streams]]),
        "AI107": os.pathsep.join([common, str(build / "client"), *spring.values()]),
    }
    execute("javac", "--release", "21", "-cp", paths["R368"], "-d", common,
            src / "Bench.java", src / "Flight.java", cwd=build)
    execute("javac", "--release", "21", "-cp", paths["AI107"], "-d", "client",
            src / "SpringPath.java", cwd=build)
    return paths


def launch(build, paths, family, inline, mode, directory=None):
    print(f"{mode} {family} inline={inline}", flush=True)
    # Pin the two pool sizes that were defaults on the measurement machine.
    execute("java", "-Xmx4g", "-Dreactor.schedulers.defaultPoolSize=16",
            "-Dreactor.schedulers.defaultBoundedElasticSize=160",
            f"-Dinline={str(inline).lower()}", f"-javaagent:{build / 'delivery.jar'}",
            "-cp", paths[family], "Bench", "spring" if family == "AI107" else "reactor",
            mode, *([directory] if directory else []), cwd=build)


def measure(build, paths, out):
    out.mkdir(parents=True, exist_ok=False)
    (out / "analysis").mkdir()
    trials = []
    with (out / "means.csv").open("w", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["id", "streams", "tokens", "duration_ms", "late_ms"])
        for i, (family, inline) in enumerate(BLOCK + BLOCK[::-1], 1):
            trial = out / f"{i:02}-{family}-{'inline' if inline else 'bounded'}"
            trial.mkdir()
            trials.append(trial)
            launch(build, paths, family, inline, "measure", trial)
            with (trial / "streams.csv").open(newline="") as data:
                rows = [r for r in csv.DictReader(data) if 2 <= int(r["round"]) < 6]
            if len(rows) != 3200 or any(int(r["tokens"]) != 150 for r in rows):
                raise ValueError(f"Incomplete trial {trial.name}")
            writer.writerow([trial.name, len(rows), 150 * len(rows),
                             mean(int(r["ns"]) for r in rows) / 1e6,
                             mean(int(r["late_ns"]) for r in rows) / 1e6])
            file.flush()
    execute("java", "-cp", build / "common", "Flight", *trials, cwd=out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["check", "measure"])
    parser.add_argument("--offline", action="store_true", help="use local Maven cache only")
    parser.add_argument("--out", type=Path, help="new directory for measure only")
    args = parser.parse_args()
    if (args.mode == "measure") != (args.out is not None):
        parser.error("only measure requires and accepts --out")
    if args.out and args.out.exists():
        parser.error("output already exists")
    with TemporaryDirectory(prefix="stream-check-") as directory:
        build = Path(directory).resolve()
        paths = compile_harness(build, args.offline)
        for family, inline in BLOCK:
            launch(build, paths, family, inline, "check")
        if args.mode == "measure":
            measure(build, paths, args.out.resolve())


if __name__ == "__main__":
    main()

"""Assemble the isolated JMeter load driver that compiles Tweebyte's follow workload on JDK 25."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tarfile
import tempfile
from urllib.request import urlopen

from catalog import ROOT
from register import file_sha

TOOLS = json.loads((ROOT / "deployment/phase-b/load-tools.json").read_bytes())


def artifact(path, url, algorithm, expected, fetch):
    if not path.exists() and fetch:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as temp:
            part = Path(temp) / path.name
            with urlopen(url, timeout=90) as response, part.open("wb") as target:
                shutil.copyfileobj(response, target)
            with part.open("rb") as stream:
                if hashlib.file_digest(stream, algorithm).hexdigest() != expected:
                    raise ValueError(f"{path.name}: download digest mismatch")
            part.replace(path)
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, algorithm).hexdigest() != expected:
            raise ValueError(f"{path.name}: cached digest mismatch")
    return path


def distribution_files(home):
    return {p.relative_to(home).as_posix(): file_sha(p) for parent in ("lib", "bin") for p in sorted((home / parent).rglob("*"))
            if p.is_file() and (parent == "lib" or p.suffix in (".jar", ".properties", ".xml") or p.name == "jmeter")}


def verify_driver(home):
    manifest = json.loads((home / "runtime.json").read_bytes())
    if manifest["pins"] != TOOLS or distribution_files(home) != manifest["sha256"]:
        raise ValueError("the JMeter distribution differs from its assembled register")
    groovy = {name + "-" + TOOLS["groovy"] + ".jar": digest for name, digest in TOOLS["modules_sha256"].items()}
    actual = {p.name: file_sha(p) for p in (home / "lib").glob("groovy*.jar")}
    if actual != groovy:
        raise ValueError("missing, duplicate or mismatched JMeter Groovy module")
    return file_sha(home / "runtime.json")


def prepare(cache, out, fetch):
    if out.exists():
        raise FileExistsError(out)
    base = "apache-jmeter-" + TOOLS["jmeter"]
    archive = artifact(cache / (base + ".tgz"), f"https://archive.apache.org/dist/jmeter/binaries/{base}.tgz",
                       "sha512", TOOLS["archive_sha512"], fetch)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        with tarfile.open(archive, "r:gz") as tar:
            tar.extractall(temp, filter="data")
        home = Path(temp) / base
        lib = home / "lib"
        for module, digest in TOOLS["modules_sha256"].items():
            version = TOOLS["groovy"]
            name = f"{module}-{version}.jar"
            url = f"https://repo.maven.apache.org/maven2/org/codehaus/groovy/{module}/{version}/{name}"
            jar = artifact(cache / ("groovy-" + version) / name, url, "sha256", digest, fetch)
            (lib / (module + "-" + TOOLS["original_groovy"] + ".jar")).unlink()
            shutil.copyfile(jar, lib / name)
        manifest = {"pins": TOOLS, "sha256": distribution_files(home)}
        (home / "runtime.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        verify_driver(home)
        home.rename(out)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--cache", type=Path, required=True, help="directory containing the verified archive and module JARs")
    cli.add_argument("--out", type=Path, required=True, help="fresh JMeter distribution directory")
    cli.add_argument("--fetch", action="store_true", help="download missing public distribution files to the cache")
    args = cli.parse_args()
    try:
        prepare(args.cache, args.out, args.fetch)
    except (OSError, ValueError, tarfile.TarError) as err:
        cli.error(str(err))

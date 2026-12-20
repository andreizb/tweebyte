"""Package the locked Chromium website journey as one ARM64 and x86-64 offline image."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

from build_images import inspect_oci, portable_tag
from catalog import ROOT
from register import file_sha


def package(revision, out):
    if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", revision):
        raise ValueError("supply the full Tweebyte source commit")
    out.mkdir(parents=True, exist_ok=False)
    archive = out / "browser.oci.tar"
    directory = "testing/phase_b/browser"
    lockfile = "frontend/package-lock.json"
    with tempfile.TemporaryDirectory(dir=out) as stage:
        context = Path(stage) / "source.tar"
        subprocess.run(["git", "-C", ROOT, "archive", "--format=tar", "--mtime=2024-01-01T00:00:00Z",
                        "--output", context.resolve(), revision, "--", lockfile, directory], check=True)
        digest = file_sha(context)
        name = "localhost/tweebyte-qualified/browser:" + portable_tag(digest, revision)
        with tarfile.open(context, "r:") as contents:
            lock = json.load(contents.extractfile(lockfile))
            playwright = lock["packages"]["node_modules/playwright-core"]["version"]
            journey = sha256(contents.extractfile(directory + "/journey.cjs").read()).hexdigest()
        with context.open("rb") as stream, (out / "browser.log").open("w") as log:
            subprocess.run(["docker", "buildx", "build", "--platform", "linux/amd64,linux/arm64", "--provenance=false",
                            "--build-arg", "SOURCE_DATE_EPOCH=1704067200", "--file", directory + "/Dockerfile",
                            "--output", f"type=oci,rewrite-timestamp=true,name={name},dest={archive}",
                            "--label", "org.opencontainers.image.revision=" + revision,
                            "--progress=plain", "-"], stdin=stream, stdout=log, stderr=subprocess.STDOUT, check=True)
    record, files, configs = inspect_oci(archive, revision, name)
    if files != {"driver/journey.cjs": journey} or any(
            config["WorkingDir"] != "/driver" or config["Entrypoint"] != ["node", "/driver/journey.cjs"]
            for config in configs.values()):
        raise ValueError("the installed browser journey or entry point differs from its source")
    register = out / "oci-images.json"
    register.write_text(json.dumps({"format": 2, "component": "browser", "source_commit": revision,
                                    "playwright": playwright, "journey_sha256": journey,
                                    "roles": {"browser": {**record, "context_sha256": digest}}},
                                   indent=2, sort_keys=True) + "\n")
    return file_sha(register)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--revision", required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    try:
        print(package(args.revision, args.out))
    except (OSError, KeyError, ValueError, tarfile.TarError, subprocess.SubprocessError) as err:
        cli.exit(2, f"Browser image qualification failed: {err}\n")

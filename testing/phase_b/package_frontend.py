"""Build the production Angular frontend once and export its verified Linux ARM64 and x86-64 OCI archive."""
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
    tree = subprocess.check_output(["git", "-C", ROOT, "rev-parse", revision + ":frontend"], text=True).strip()
    oci = out / "frontend.oci.tar"
    with tempfile.TemporaryDirectory(dir=out) as stage:
        context = Path(stage) / "frontend.tar"
        subprocess.run(["git", "-C", ROOT, "archive", "--format=tar", "--mtime=2024-01-01T00:00:00Z",
                        "--output", context.resolve(), revision + ":frontend"], check=True)
        digest = file_sha(context)
        name = "localhost/tweebyte-qualified/frontend:" + portable_tag(digest, revision)
        with tarfile.open(context, "r:") as source:
            nginx = source.extractfile("nginx.conf").read()
            main_config = source.extractfile("nginx-main.conf") if "nginx-main.conf" in source.getnames() else None
            nginx_main = main_config.read() if main_config else None
            app_config = source.extractfile("deploy/config.json").read()
        settings = json.loads(app_config)
        if settings["useMock"] or not any(g["id"] == settings["activeGatewayId"] and g["baseUrl"] == "" for g in settings["gateways"]):
            raise ValueError("the production frontend must use the active same-origin gateway")
        with context.open("rb") as stream, (out / "frontend.log").open("w") as log:
            subprocess.run(["docker", "buildx", "build", "--platform", "linux/amd64,linux/arm64", "--provenance=false",
                            "--build-arg", "SOURCE_DATE_EPOCH=1704067200",
                            "--output", f"type=oci,name={name},dest={oci}", "--label", "org.opencontainers.image.revision=" + revision,
                            "--progress=plain", "-"], stdin=stream, stdout=log, stderr=subprocess.STDOUT, check=True)
    record, files, configs = inspect_oci(oci, revision, name)
    static = "usr/share/nginx/html/"
    conf = "etc/nginx/conf.d/default.conf"
    server_files = {conf: sha256(nginx).hexdigest()}
    if nginx_main is not None:
        server_files["etc/nginx/nginx.conf"] = sha256(nginx_main).hexdigest()
    if (any(files.get(path) != digest for path, digest in server_files.items())
            or files.get(static + "assets/config.json") != sha256(app_config).hexdigest()
            or static + "index.html" not in files or not any(f.startswith(static + "main") and f.endswith(".js") for f in files)
            or any(f not in server_files and not f.startswith(static) for f in files)
            or (nginx_main is not None and any(c.get("User") != "nginx:nginx" for c in configs.values()))
            or any("80/tcp" not in c["ExposedPorts"] or c["Entrypoint"] != ["/docker-entrypoint.sh"] for c in configs.values())):
        raise ValueError("the packaged website differs from the production assets or nginx configuration")
    assets = out / "frontend-files.json"
    assets.write_text(json.dumps(files, indent=2, sort_keys=True) + "\n")
    register = out / "oci-images.json"
    register.write_text(json.dumps({"format": 2, "component": "frontend", "source_commit": revision, "source_tree": tree,
                                    "roles": {"frontend": {**record, "context_sha256": digest, "files_sha256": file_sha(assets)}}},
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
        cli.exit(2, f"Frontend image qualification failed: {err}\n")

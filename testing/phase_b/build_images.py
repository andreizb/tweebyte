"""Build local native images or portable OCI archives from qualified binary contexts and verify their installed files."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import tarfile

from catalog import ROLES
from package_matrix import bundle_key
from register import file_sha, hash_stream


def portable_tag(context, revision):
    if not re.fullmatch(r"[a-f0-9]{64}", context) or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", revision):
        raise ValueError("the portable image tag requires its full context digest and source revision")
    return sha256((context + ":" + revision).encode("ascii")).hexdigest()


def installed_files(image_id, platform):
    lines = subprocess.check_output(["docker", "run", "--rm", "--network", "none", "--read-only", "--platform", platform,
                                     "--entrypoint", "sh", image_id, "-ec",
                                     "cd /app && find . -type f -exec sha256sum {} +"], text=True).splitlines()
    return {path.removeprefix("./"): sha for sha, path in (line.split(None, 1) for line in lines)}


def context_files(archive):
    with tarfile.open(archive, "r:") as contents:
        expected = {}
        for member in contents:
            if member.name.startswith("bundle/") and member.isfile():
                with contents.extractfile(member) as stream:
                    expected[member.name.removeprefix("bundle/")] = hash_stream(stream)
        return expected


def blob(layout, description):
    digest = description["digest"]
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
        raise ValueError("invalid OCI blob digest")
    member = layout.getmember("blobs/sha256/" + digest[7:])
    if not member.isfile() or member.size != description["size"]:
        raise ValueError("OCI blob size differs from its descriptor")
    return layout.extractfile(member)


def metadata(layout, description):
    with blob(layout, description) as data:
        content = data.read()
    if "sha256:" + sha256(content).hexdigest() != description["digest"]:
        raise ValueError("OCI metadata digest mismatch")
    return json.loads(content)


def inspect_oci(path, revision, name):
    platforms = {}
    configs = {}
    checked_layers = set()
    with tarfile.open(path, "r:") as layout:
        with layout.extractfile("index.json") as index:
            root, = json.load(index)["manifests"]
        if root.get("annotations", {}).get("io.containerd.image.name") != name:
            raise ValueError("OCI archive was given a different local image name")
        application = None
        for item in metadata(layout, root)["manifests"]:
            manifest = metadata(layout, item)
            settings = metadata(layout, manifest["config"])
            platform = settings["os"] + "/" + settings["architecture"]
            declared = item["platform"]
            config = settings["config"]
            if (platform in platforms or platform != declared["os"] + "/" + declared["architecture"]
                    or config["Labels"]["org.opencontainers.image.revision"] != revision):
                raise ValueError("unexpected OCI platform or revision")
            for layer in manifest["layers"]:
                if layer["digest"] not in checked_layers:
                    with blob(layout, layer) as data:
                        if "sha256:" + hash_stream(data) != layer["digest"]:
                            raise ValueError("OCI layer digest mismatch")
                    checked_layers.add(layer["digest"])
            top = manifest["layers"][-1]
            if application is not None and application != top:
                raise ValueError("the two platforms contain different application layers")
            application = top
            platforms[platform] = item["digest"]
            configs[platform] = config
        if set(platforms) != {"linux/amd64", "linux/arm64"}:
            raise ValueError("the OCI archive requires both x86-64 and ARM64")
        observed = {}
        with blob(layout, application) as data, tarfile.open(fileobj=data, mode="r|*") as layer:
            for member in layer:
                if member.isdir():
                    continue
                if not member.isfile() or member.name in observed:
                    raise ValueError("unexpected file in the application layer")
                with layer.extractfile(member) as stream:
                    observed[member.name] = hash_stream(stream)
    record = {"archive": path.name, "archive_sha256": file_sha(path), "index_digest": root["digest"], "platforms": platforms,
              "tag": name, "reference": name.rsplit(":", 1)[0] + "@" + root["digest"],
              "application_layer": application["digest"], "installed_files": len(observed)}
    return record, observed, configs


def build(contexts, digest, platform, out):
    manifest = contexts / "manifest.json"
    if not re.fullmatch(r"[a-f0-9]{64}", digest) or file_sha(manifest) != digest:
        raise ValueError("the binary context manifest differs from the selected digest")
    spec = json.loads(manifest.read_text())
    directory = spec.get("component") == "user-directory"
    required = {"user"} if directory else {"gateway", *ROLES}
    if (set(spec["roles"]) != required or spec["format"] != 1 or (directory and spec["host"] != "micronaut-native")
            or spec.get("component") not in (None, "user-directory")):
        raise ValueError("incomplete or unknown binary context manifest")
    out.mkdir(parents=True, exist_ok=False)
    verified = {}
    portable = platform is None
    for role, record in spec["roles"].items():
        archive = contexts / (role + ".tar")
        target = record["target"]
        if (archive.name != record["context"] or file_sha(archive) != record["context_sha256"]
                or target not in (("frozen-jar",) if directory else ("frozen-boot", "frozen-classpath"))):
            raise ValueError(role + " has a different binary context or entry point")
        expected = context_files(archive)
        if expected["app.jar"] != record["app_sha256"] or expected["runtime-tree.json"] != record["tree_sha256"]:
            raise ValueError(role + " package or tree differs from the selected context")
        entry = ["/app/start"] if target == "frozen-classpath" else ["java", "-jar", "/app/app.jar"]
        iid = out / (role + ".iid")
        oci = out / (role + ".oci.tar")
        tag = portable_tag(record["context_sha256"], spec["source_commit"])
        name = "localhost/tweebyte-qualified/" + bundle_key(spec["host"], role) + ":" + tag
        output = (["--output", f"type=oci,name={name},dest={oci}"] if portable else ["--load", "--iidfile", str(iid)])
        with archive.open("rb") as stream, (out / (role + ".log")).open("w") as log:
            subprocess.run(["docker", "buildx", "build", *output, "--provenance=false", "--network=none",
                            "--build-arg", "SOURCE_DATE_EPOCH=1704067200",
                            "--platform", platform or "linux/amd64,linux/arm64", "--target", target,
                            "--label", "org.opencontainers.image.revision=" + spec["source_commit"], "-"],
                           stdin=stream, stdout=log, stderr=subprocess.STDOUT, check=True)
        if portable:
            archive_record, files, configs = inspect_oci(oci, spec["source_commit"], name)
            if (files != {"app/" + key: value for key, value in expected.items()}
                    or any(config["User"] != "65532:65532" or config["Entrypoint"] != entry for config in configs.values())):
                raise ValueError(role + " OCI application files, entry point or user differ from the qualified context")
            verified[role] = {**record, **archive_record}
            continue
        image, = json.loads(subprocess.check_output(["docker", "image", "inspect", iid.read_text().strip()]))
        image_id = image["Id"]
        if (not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id) or image["Config"]["User"] != "65532:65532"
                or image["Config"]["Entrypoint"] != entry or image["Os"] + "/" + image["Architecture"] != platform):
            raise ValueError(role + " built a different runtime configuration")
        observed = installed_files(image_id, platform)
        if observed != expected or observed["app.jar"] != record["app_sha256"]:
            raise ValueError(role + " image files differ from the qualified context")
        verified[role] = {**record, "image_id": image_id, "installed_files": len(observed)}
    result = {**spec, "format": 2 if portable else 1, "context_manifest_sha256": digest, "platform": platform, "roles": verified}
    register = out / ("oci-images.json" if portable else "local-images.json")
    register.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return register


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--contexts", type=Path, required=True)
    cli.add_argument("--manifest-sha256", required=True)
    variant = cli.add_mutually_exclusive_group(required=True)
    variant.add_argument("--platform", choices=("linux/arm64", "linux/amd64"), help="load and inspect images for this platform")
    variant.add_argument("--portable", action="store_true", help="export and inspect an offline two-architecture OCI archive per role")
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    try:
        print(build(args.contexts, args.manifest_sha256, args.platform, args.out))
    except (OSError, KeyError, ValueError, tarfile.TarError, subprocess.SubprocessError) as err:
        cli.exit(2, f"Local image qualification failed: {err}\n")

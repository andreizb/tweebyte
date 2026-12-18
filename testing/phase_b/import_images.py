"""Import verified OCI archives into the local Docker engine and emit their immutable references."""
import argparse
import json
from pathlib import Path
import re
import subprocess

from build_images import portable_tag
from catalog import ROLES
from register import file_sha


def install(register, digest):
    if not re.fullmatch(r"[a-f0-9]{64}", digest) or file_sha(register) != digest:
        raise ValueError("the OCI image register differs from the selected digest")
    spec = json.loads(register.read_text())
    component = spec.get("component")
    if component not in (None, "frontend", "browser", "user-directory") or (component == "user-directory" and spec.get("host") != "micronaut-native"):
        raise ValueError("unknown OCI image component")
    required = {"frontend": {"frontend"}, "browser": {"browser"}, "user-directory": {"user"}}.get(component, {"gateway", *ROLES})
    if set(spec["roles"]) != required or spec["format"] not in (1, 2):
        raise ValueError("incomplete or unknown OCI image register")
    archives = {}
    for role, record in spec["roles"].items():
        path = register.parent / (role + ".oci.tar")
        if path.name != record["archive"] or file_sha(path) != record["archive_sha256"]:
            raise ValueError(role + " failed the OCI archive checksum")
        reference = record["reference"]
        tag = (portable_tag(record["context_sha256"], spec["source_commit"]) if spec["format"] == 2
               else record["context_sha256"][:24])
        if (not re.fullmatch(r"localhost/tweebyte-qualified/[a-z0-9-]+@sha256:[0-9a-f]{64}", reference)
                or record["tag"] != reference.split("@")[0] + ":" + tag
                or reference.split("@")[1] != record["index_digest"]):
            raise ValueError(role + " has an inconsistent OCI name or index digest")
        found = subprocess.check_output(["docker", "image", "ls", "--no-trunc", "-q", "--filter", "reference=" + record["tag"]], text=True).strip()
        if found:
            image, = json.loads(subprocess.check_output(["docker", "image", "inspect", record["tag"]]))
            if reference not in image["RepoDigests"]:
                raise ValueError(role + " local tag already belongs to a different image")
        else:
            archives[role] = path
    result = {}
    for role, record in spec["roles"].items():
        if role in archives:
            subprocess.run(["docker", "image", "load", "--quiet", "-i", str(archives[role])], check=True, stdout=subprocess.DEVNULL)
        ref = record["reference"]
        image, = json.loads(subprocess.check_output(["docker", "image", "inspect", ref]))
        if ref not in image["RepoDigests"]:
            raise ValueError(role + " Docker engine did not retain the portable index digest")
        result[role] = ref
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--register", type=Path, required=True)
    cli.add_argument("--register-sha256", required=True)
    args = cli.parse_args()
    try:
        print(json.dumps(install(args.register, args.register_sha256), sort_keys=True, indent=2))
    except (OSError, KeyError, ValueError, subprocess.SubprocessError) as err:
        cli.exit(2, f"Local OCI import failed: {err}\n")

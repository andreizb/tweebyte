"""Record and verify the Docker server and the running database for native website checks."""
import json
from pathlib import Path
import re

from check_gateway_collections import docker
from register import file_sha


PLATFORMS = {"linux/amd64": "Linux x86_64", "linux/arm64": "Linux aarch64"}
FILENAME = "database-platform.json"


def require_host(required):
    platform, version = docker("version", "--format", "{{.Server.Os}}/{{.Server.Arch}} {{.Server.Version}}").split()
    if platform != required:
        raise ValueError(f"the database requires a {required} Docker server, observed {platform}")
    return {"platform": platform, "version": version}


def validate(observed, required, image, container):
    host, database = observed["docker_server"], observed["database"]
    if (required not in PLATFORMS or host["platform"] != required or not host["version"]
            or database["uname"] != PLATFORMS[required] or database["image"] != image
            or database["container"] != container or not re.fullmatch(r"[a-f0-9]{64}", container)
            or not re.fullmatch(r"sha256:[a-f0-9]{64}", database["image_id"])):
        raise ValueError(f"the Docker server and the running database must both match {required} and the selected image")


def capture(directory, required, image, container):
    host = require_host(required)
    identity, reference, image_id = docker("container", "inspect", "--format", "{{.Id}} {{.Config.Image}} {{.Image}}", container).split()
    observed = {"docker_server": host, "database": {"container": identity, "image": reference, "image_id": image_id,
                                                    "uname": docker("exec", container, "uname", "-sm")}}
    validate(observed, required, image, container)
    path = directory / FILENAME
    path.write_text(json.dumps(observed, indent=2, sort_keys=True) + "\n")
    return {"required": required, "sha256": file_sha(path)}


def verify(directory, record, required):
    witness = record.get("native_database_platform", {})
    path = Path(directory) / FILENAME
    if witness.get("required") != required or not path.is_file() or file_sha(path) != witness.get("sha256"):
        raise ValueError(f"{path}: missing or changed native database platform evidence for {required}")
    state = record["database_at_teardown"]
    if state.get("Status") != "running" or state.get("ExitCode") != 0 or state.get("OOMKilled") is not False:
        raise ValueError(f"{path}: the native database did not remain running through verification")
    validate(json.loads(path.read_bytes()), required, record["db_image"], state["container"])

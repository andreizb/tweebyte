"""Package the exact executable bytes from a successful native gateway qualification for Docker BuildKit."""
import argparse
import io
import json
from pathlib import Path
import tarfile
import tempfile

from catalog import ROLES, ROOT, SOCIAL_GATEWAY_CASES
from directory_inventory import directory_receipts
from fixture import DOWNLOAD, PREVIEW
from package_matrix import bundle_key
from plan import gateway_receipts
from register import PINS, file_sha, hash_stream, verify


def add_member(archive, name, size, stream, executable=False):
    member = tarfile.TarInfo(name)
    member.size = size
    member.mode = 0o555 if executable else 0o444
    archive.addfile(member, stream)


def pack_role(archive_path, dockerfile, folder, host, engine, role, receipt, reference):
    thin = (folder / "lib").is_dir()
    files = {"app.jar", "runtime-tree.json"}
    if thin:
        files.add("start")
        for jar in (folder / "lib").iterdir():
            if not jar.is_file() or jar.is_symlink() or jar.suffix != ".jar":
                raise ValueError(f"{role} has an unexpected classpath member")
            files.add("lib/" + jar.name)
    top = {"app.jar", "start", "runtime-tree.json"} | ({"lib"} if thin else set())
    if folder.is_symlink() or any(p.is_symlink() or p.name not in top for p in folder.iterdir()):
        raise ValueError(f"{role} has unexpected bundle contents")
    registered = verify(folder if thin else folder / "app.jar", folder / "runtime-tree.json", host, engine, role)
    expected = {**registered["packages"], "runtime-tree.json": registered["tree_sha256"]}
    if (registered != reference or set(expected) != files or expected["app.jar"] != receipt["packages"][role]
            or registered["tree_sha256"] != receipt["tree_sha256"][role]):
        raise ValueError(role + " package or resolved library tree differs from the gateway qualification")
    if role in ROLES:
        for observed in receipt["loaded"][role].values():
            if registered["shared"][observed["coordinate"]]["sha256"] != observed["jar_sha256"]:
                raise ValueError(role + " differs from the provider or driver loaded at qualification")
    sources = {name: folder / name for name in files}
    return pack_files(archive_path, dockerfile, sources, expected, "frozen-classpath" if thin else "frozen-boot")


def pack_files(archive_path, dockerfile, sources, expected, target):
    with tarfile.open(archive_path, "w") as archive:
        add_member(archive, "Dockerfile", len(dockerfile), io.BytesIO(dockerfile))
        for name, source in sorted(sources.items()):
            with source.open("rb") as stream:
                add_member(archive, "bundle/" + name, source.stat().st_size, stream, executable=name == "start")
    # Check the copied bytes too. A concurrent change to a source file invalidates the package.
    with tarfile.open(archive_path, "r:") as archive:
        for name in sources:
            with archive.extractfile("bundle/" + name) as stream:
                if hash_stream(stream) != expected[name]:
                    raise ValueError("the binary context copied a different " + name)
    return {"context": archive_path.name, "context_sha256": file_sha(archive_path), "app_sha256": expected["app.jar"],
            "tree_sha256": expected["runtime-tree.json"], "files": len(sources), "target": target}


def prepare_directory(build, receipts, out):
    observed = directory_receipts(receipts, build)
    if not observed or any(proof["status"] != "passed" for proof, _, _ in observed.values()):
        raise ValueError("select successful native user directory receipts for this build")
    register = json.loads((build / "build.json").read_bytes())
    dockerfile = (ROOT / "deployment/phase-b/Native.Dockerfile").read_bytes()
    if f"FROM {register['jdk_image']} AS java25".encode() not in dockerfile.splitlines():
        raise ValueError("native directory base JDK differs from the package register")
    files = {name: build / "bundle" / name for name in register["packages"]}
    if any((name != "app.jar" and (Path(name).parent != Path("lib") or Path(name).suffix != ".jar"))
           or path.is_symlink() for name, path in files.items()):
        raise ValueError("unexpected file in the native directory application classpath")
    files["runtime-tree.json"] = build / "runtime-tree.json"
    expected = {**register["packages"], "runtime-tree.json": register["tree"]}
    if out.exists():
        raise FileExistsError(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        stage = Path(temp) / "contexts"
        stage.mkdir()
        role = pack_files(stage / "user.tar", dockerfile, files, expected, "frozen-jar")
        manifest = {"format": 1, "component": "user-directory", "host": "micronaut-native", "caller": "reactive",
                    "source_commit": register["source"], "jdk_image": register["jdk_image"], "jdk": PINS["jdk"],
                    "qualification_sha256": {e: row[2] for e, row in sorted(observed.items())},
                    "package_register_sha256": file_sha(build / "build.json"), "roles": {"user": role}}
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        stage.rename(out)
    return manifest


def verify_media_journey(journey):
    result = journey.get("result", {})
    references = result.get("media_references", {})
    expected = {"tweet": [DOWNLOAD, PREVIEW], "interaction": [DOWNLOAD, PREVIEW, PREVIEW]}
    if (result.get("verified_by_sql") is not True or result.get("media_ids") != [DOWNLOAD, PREVIEW, DOWNLOAD]
            or not isinstance(references, dict) or references.keys() != expected.keys()
            or any(not isinstance(ids, list) or not all(isinstance(item, str) for item in ids)
                   or sorted(ids) != sorted(expected[role]) for role, ids in references.items())):
        raise ValueError("the website receipt must verify ordered attachments and both services' media-reference views")


def prepare(build, evidence, out):
    ((host, engine, caller), (receipt, _, digest, complete)), = gateway_receipts([evidence]).items()
    expected_cases = set(SOCIAL_GATEWAY_CASES.values()) | {"hashtag-search", "interaction-counts", "tweet-media-write"}
    if not complete or not expected_cases <= receipt["journeys"].keys() or any(
            result.get("status") != "passed" for result in receipt["journeys"].values()):
        raise ValueError("the supplied whole-application gateway qualification is incomplete")
    verify_media_journey(receipt["journeys"]["tweet-media-write"])
    revision = (build / "source-commit.txt").read_text().strip()
    if revision != receipt["source_commit"] or any(receipt["jdk"].get(role) != PINS["jdk"] for role in ("gateway", *ROLES)):
        raise ValueError("the build source or running JDK differs from the qualification")
    dockerfile = (ROOT / "deployment/phase-b/Native.Dockerfile").read_bytes()
    base = (build / "jdk-image.txt").read_text().strip()
    if base != receipt["jdk_image"] or f"FROM {base} AS java25".encode() not in dockerfile.splitlines():
        raise ValueError("the runtime image must match the JDK image used to build and qualify the services")
    register = evidence.with_name("package-register.json")
    references = json.loads(register.read_text())
    if set(references) != {"gateway", *ROLES} or out.exists():
        raise ValueError("supply a complete service register and a fresh destination")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        stage = Path(temp) / "contexts"
        stage.mkdir()
        roles = {}
        for role in ("gateway", *ROLES):
            roles[role] = pack_role(stage / (role + ".tar"), dockerfile, build / "bundles" / bundle_key(host, role),
                                    host, engine, role, receipt, references[role])
        manifest = {"format": 1, "source_commit": revision, "qualification_sha256": digest,
                    "package_register_sha256": file_sha(register), "host": host, "engine": engine,
                    "caller": caller, "jdk_image": base, "jdk": PINS["jdk"], "roles": roles}
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        stage.rename(out)
    return manifest


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--build", required=True, type=Path, help="native service build directory")
    proof = cli.add_mutually_exclusive_group(required=True)
    proof.add_argument("--gateway-receipt", type=Path)
    proof.add_argument("--directory-receipt", type=Path, nargs="+")
    cli.add_argument("--out", required=True, type=Path)
    args = cli.parse_args()
    try:
        if args.directory_receipt:
            prepare_directory(args.build, args.directory_receipt, args.out)
        else:
            prepare(args.build, args.gateway_receipt, args.out)
    except (OSError, KeyError, ValueError, tarfile.TarError) as err:
        cli.exit(2, f"Cannot package the qualified images: {err}\n")
    print(file_sha(args.out / "manifest.json"))

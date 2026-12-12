"""Make one relocatable Quarkus Collections package from the five functionally qualified engine builds."""
import argparse
import gzip
from hashlib import sha256
import io
import json
from pathlib import Path
import tarfile
import tempfile

from catalog import ENGINES
from check_quarkus_service import loaded_clients
from register import QUARKUS_PLATFORMS, file_sha, verify

START = b'''#!/bin/sh
set -eu
case "${TWEEBYTE_DATABASE_ENGINE:?set the database engine}" in
    postgresql|oracle|sqlserver|mysql|mariadb) ;;
    *) echo 'Unknown database engine' >&2; exit 2 ;;
esac
: "${COLLECTION_DB_URL:?set the service database URL}" "${DB_USER:?set the database user}" "${DB_PASSWORD:?set the database password}"
root=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec java -jar "$root/engines/$TWEEBYTE_DATABASE_ENGINE/quarkus-run.jar" "$@"
'''
COMMON = ("org.hibernate.orm.hibernate-core", "org.hibernate.reactive.hibernate-reactive-core",
          "io.quarkus.quarkus-core", "io.quarkus.quarkus-hibernate-reactive", "io.vertx.vertx-core", "io.vertx.vertx-sql-client",
          "io.smallrye.reactive.mutiny", "jakarta.persistence.jakarta.persistence-api")


def add(archive, name, data, mode=0o444):
    entry = tarfile.TarInfo(name)
    entry.size, entry.mode = len(data), mode
    archive.addfile(entry, io.BytesIO(data))


def package(qualifications, out, platform="3.40.2"):
    sources = {}
    register = {"format": 1, "engines": {}}
    common = None
    for folder in qualifications:
        receipt = json.loads((folder / "receipt.json").read_text())
        engine = receipt["engine"]
        if engine in sources or engine not in ENGINES or receipt.get("error"):
            raise ValueError("expected one successful native qualification for each engine")
        if (receipt["platform"] != platform or receipt["shared_pins"]
                or receipt["candidate_pins"] != (platform == "3.40.2")):
            raise ValueError(f"{engine} was not qualified on the requested Quarkus {platform} configuration")
        if receipt["http"].get("same_batch_after_constraint_removal") != 200 or receipt["independent_sql"].get("failed_batch_rows") != 0:
            raise ValueError("missing committed and rolled-back batch evidence for " + engine)
        files = {}
        for path in sorted((folder / "bundle").rglob("*")):
            if path.is_symlink():
                raise ValueError("unexpected symlink in standalone package")
            if path.is_file():
                files[path.relative_to(folder / "bundle").as_posix()] = file_sha(path)
        jars = {k: v for k, v in files.items() if k.endswith(".jar")}
        if jars != receipt["package_sha256"] or file_sha(folder / "runtime-tree.json") != receipt["tree_sha256"]:
            raise ValueError("package differs from its qualified contents for " + engine)
        if files != receipt.get("bundle_files"):
            raise ValueError("non-JAR runtime files differ from the engine qualification")
        effective = verify(folder / "bundle", folder / "runtime-tree.json", "quarkus-orm", engine, "tweet", quarkus_platform=platform)
        clients = loaded_clients(folder / "classes.log", jars, engine)
        for coordinate, client in clients.items():
            if any(client[k] != effective["shared"][coordinate][k] for k in ("path", "version", "sha256")):
                raise ValueError(f"{engine} loaded a different {coordinate} from the registered platform")
        if "loaded_clients" in receipt and receipt["loaded_clients"] != clients:
            raise ValueError(f"{engine} loaded SQL client sources changed since qualification")
        shared = {}
        for component in COMMON:
            match = [row for row in receipt["loaded"] if Path(row["path"]).name.startswith(component + "-")
                     and Path(row["path"]).name[len(component)+1:][:1].isdigit()]
            if len(match) != 1 or jars.get(match[0]["path"]) != match[0]["sha256"]:
                raise ValueError("missing or duplicate loaded " + component)
            shared[component] = (Path(match[0]["path"]).name, match[0]["sha256"])
        identity = {"platform": receipt["platform"], "jdk_image": receipt["jdk_image"], "libraries": shared,
                    "source_inputs": receipt["source_inputs"]}
        if common is not None and common != identity:
            raise ValueError("the engine packages do not share the same evaluated libraries and JDK")
        common = identity
        sources[engine] = folder
        register["engines"][engine] = {"files": files, "tree_sha256": receipt["tree_sha256"], "loaded_clients": clients}
    if set(sources) != set(ENGINES):
        raise ValueError("all five native engine packages are required")
    register["common"] = common
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temporary:
        target = Path(temporary) / "candidate.tar.gz"
        known = {}
        with target.open("wb") as raw, gzip.GzipFile(fileobj=raw, filename="", mode="wb", mtime=0, compresslevel=1) as gz:
            with tarfile.open(fileobj=gz, mode="w|", format=tarfile.GNU_FORMAT) as tar:
                add(tar, "start", START, 0o555)
                add(tar, "manifest.json", (json.dumps(register, indent=2, sort_keys=True) + "\n").encode())
                for engine in sorted(sources):
                    folder = sources[engine]
                    add(tar, f"trees/{engine}.json", (folder / "runtime-tree.json").read_bytes())
                    for name, digest in sorted(register["engines"][engine]["files"].items()):
                        destination = f"engines/{engine}/{name}"
                        if digest in known:
                            link = tarfile.TarInfo(destination)
                            link.type, link.linkname, link.mode = tarfile.LNKTYPE, known[digest], 0o444
                            tar.addfile(link)
                        else:
                            data = (folder / "bundle" / name).read_bytes()
                            if sha256(data).hexdigest() != digest:
                                raise ValueError("source package changed while assembling " + destination)
                            add(tar, destination, data)
                            known[digest] = destination
        # Publish this local file atomically, without replacing a previous package.
        out.hardlink_to(target)
    return file_sha(out)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--qualification", action="append", required=True, type=Path)
    cli.add_argument("--out", required=True, type=Path)
    cli.add_argument("--platform", choices=QUARKUS_PLATFORMS, default="3.40.2")
    args = cli.parse_args()
    print(package(args.qualification, args.out, args.platform))

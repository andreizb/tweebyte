"""Verify that a genuine unmediated JDBC read is detected on the same connection as a valid ORM read."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from zipfile import ZipFile

from catalog import DIRECT_ORM, ROOT
from check_fixture import IMAGES, Server, VERSION
from check_jdbc_calls import READER, read_stacks
from check_users import JDBC, JDK
from package_matrix import bundle_key
from register import file_sha
from schema import migrations

CONTROL = ROOT / "testing/phase_b/jdbc_trace/JdbcBypassControl.java"


def verify(receipt_path, build, observer, dest):
    dest = dest.resolve()
    record = json.loads(receipt_path.read_text())
    engine, host = record["engine"], record["host"]
    driver = record["loaded"]["user"]["driver"]
    package = build / "bundles" / bundle_key(host, "user") / "app.jar"
    proof = {"engine": engine, "source_commit": record["source_commit"], "gateway_receipt_sha256": file_sha(receipt_path),
             "control_sha256": file_sha(CONTROL), "reader_sha256": file_sha(READER), "observer_sha256": file_sha(observer),
             "user_package_sha256": file_sha(package), "driver": driver, "jdk_image": JDK, "db_image": IMAGES[engine]}
    if (host not in DIRECT_ORM or record.get("error") or proof["user_package_sha256"] != record["packages"]["user"]
            or proof["observer_sha256"] != record["observer_sha256"] or record["jdk_image"] != JDK or record["db_image"] != IMAGES[engine]
            or (build / "source-commit.txt").read_text().strip() != record["source_commit"]):
        raise ValueError("the control requires the qualified native service, observer, JDK and database image")
    dest.mkdir(parents=True, exist_ok=False)
    server = Server(engine)
    try:
        with tempfile.TemporaryDirectory(dir=dest) as scratch:
            jars = Path(scratch)
            with ZipFile(package) as boot:
                for member in boot.namelist():
                    if member.startswith("BOOT-INF/lib/") and member.endswith(".jar"):
                        with boot.open(member) as original, (jars / Path(member).name).open("xb") as copy:
                            shutil.copyfileobj(original, copy)
            name = Path(driver["path"]).name
            if file_sha(jars / name) != driver["jar_sha256"]:
                raise ValueError("control driver differs from the observed physical driver")
            server.start()
            server.provision("user")
            for sql in migrations(engine, "user").values():
                server.sql(sql, "user")
            proof["db_version"] = server.sql(VERSION[engine])
            url, user = JDBC[engine]
            source = "/src/ro/tweebyte/verification/JdbcBypassControl.java"
            command = ["docker", "run", "--rm", "--cpus", "1", "--memory", "768m", "--network", "container:" + server.container,
                       "--mount", f"type=bind,src={jars},dst=/jars,readonly", "--mount", f"type=bind,src={dest},dst=/proof",
                       "--mount", f"type=bind,src={observer.resolve()},dst=/observer.jar,readonly",
                       "--mount", f"type=bind,src={CONTROL},dst={source},readonly",
                       "-e", "TWEEBYTE_USER_DB_PASSWORD", "-e", "TWEEBYTE_USER_JDBC_URL=" + url, "-e", "TWEEBYTE_USER_DB_USER=" + user,
                       JDK, "java", "-Xmx384m", "-javaagent:/observer.jar", "--class-path", "/jars/*", source]
            with (dest / "control.log").open("w") as log:
                subprocess.run(command, env={**os.environ, "TWEEBYTE_USER_DB_PASSWORD": server.password},
                               check=True, stdout=log, stderr=subprocess.STDOUT)
        if int(server.sql("SELECT COUNT(*) FROM users;", "user")) != 0:
            raise ValueError("the control unexpectedly changed the users table")
        for key in ("through-orm", "with-bypass", "with-pool-name"):
            filename = key + ".jfr"
            result = read_stacks(dest, "platform", {filename: {"driver": name, "scope": "social", "routing_pool": key == "with-pool-name"}})
            proof[key] = {"jfr_sha256": file_sha(dest / filename), "reader_exit": result.returncode}
            if key == "through-orm":
                if result.returncode:
                    raise ValueError("the reader rejected the normal ORM read: " + result.stderr)
                path, count, migrations_seen, startup, setups = result.stdout.strip().split("\t")
                if path != filename or int(count) < 1 or (migrations_seen, startup, setups) != ("0", "0", "0"):
                    raise ValueError("missing physical ORM read in the positive control")
                proof[key]["physical_entries"] = int(count)
            else:
                thread = "main" if key == "with-bypass" else "tweebyte-reader:connection-adder"
                reason = f"JDBC bypass or unclassified stack in {filename} on {thread} from ro.tweebyte.verification.JdbcBypassControl."
                if result.returncode == 0 or reason not in result.stderr:
                    raise ValueError("the reader did not reject the real direct JDBC call: " + result.stderr)
                proof[key]["detected"] = True
    except Exception as error:
        proof["error"] = str(error)
        raise
    finally:
        try:
            server.close()
        finally:
            (dest / "receipt.json").write_text(json.dumps(proof, indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--gateway-receipt", type=Path, required=True)
    cli.add_argument("--build", type=Path, required=True)
    cli.add_argument("--observer", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    verify(args.gateway_receipt, args.build, args.observer, args.out)

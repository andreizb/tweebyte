"""Verify the selected isolation on the same JDBC connection used by a real Spring Data user query."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from admission import effective_isolation
from catalog import ENGINES, ROOT
from check_fixture import IMAGES, Server, VERSION
from check_users import JDBC, JDK, extract_user_source
from plan import LEVELS, isolation
from register import file_sha
from schema import migrations


def qualified(engine, dest, cache):
    dest.mkdir(parents=True, exist_ok=False)
    server = Server(engine)
    revision = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    receipt = {"engine": engine, "image": IMAGES[engine], "jdk_image": JDK, "source_commit": revision,
               "reports": [], "observations": []}
    snapshot = tempfile.TemporaryDirectory(dir=dest)
    try:
        source = extract_user_source(revision, snapshot.name)
        server.start()
        server.provision("user")
        for sql in migrations(engine, "user").values():
            server.sql(sql, "user")
        receipt["version"] = server.sql(VERSION[engine])
        levels = LEVELS[engine]
        batches = [levels]
        if engine == "sqlserver":
            server.sql("ALTER DATABASE tb_user SET ALLOW_SNAPSHOT_ISOLATION ON;")
            batches = [[level for level in levels if level != "READ COMMITTED RCSI"], ["READ COMMITTED RCSI"]]
        jdbc, user = JDBC[engine]
        for number, batch in enumerate(batches):
            if engine == "sqlserver" and number == 1:
                server.sql("ALTER DATABASE tb_user SET READ_COMMITTED_SNAPSHOT ON;")
            name = f"connections-{number}.json"
            cmd = ["docker", "run", "--rm", "--cpus", "1", "--memory", "1792m", "--network", "container:" + server.container,
                   "--mount", f"type=bind,src={source},dst=/src",
                   "--mount", f"type=bind,src={cache.resolve()},dst=/root/.m2",
                   "--mount", f"type=bind,src={dest.resolve()},dst=/proof", "-w", "/src",
                   "-e", "MAVEN_OPTS=-Xmx640m", "-e", "TWEEBYTE_DB_ENGINE=" + engine,
                   "-e", "TWEEBYTE_USER_JDBC_URL=" + jdbc, "-e", "TWEEBYTE_USER_DB_USER=" + user,
                   "-e", "TWEEBYTE_USER_DB_PASSWORD", "-e", "TWEEBYTE_ISOLATION_LEVELS=" + ",".join(batch),
                   "-e", "TWEEBYTE_ISOLATION_RESULT=/proof/" + name, JDK, "./mvnw", "-B", "-ntp", "-Pphase-b",
                   "-Dtest=WorkloadIsolationDatabaseTests", "test"]
            with (dest / f"functional-{number}.log").open("w") as out:
                subprocess.run(cmd, check=True, stdout=out, stderr=subprocess.STDOUT,
                               env={**os.environ, "TWEEBYTE_USER_DB_PASSWORD": server.password})
            suite, = (source / "target/surefire-reports").glob("TEST-*.WorkloadIsolationDatabaseTests.xml")
            report = dest / f"tests-{number}.xml"
            report.write_bytes(suite.read_bytes())
            counts = ET.parse(report).getroot().attrib
            if any(int(counts[k]) != expected for k, expected in (("tests", 1), ("errors", 0), ("failures", 0), ("skipped", 0))):
                raise ValueError(f"real isolation check failed or skipped {batch}")
            receipt["reports"].append({"levels": list(batch), "report_sha256": file_sha(report)})
            rows = json.loads((dest / name).read_text())
            if [r["requested"] for r in rows] != list(batch):
                raise ValueError("incomplete set of requested levels")
            for row in rows:
                row["effective"] = effective_isolation(engine, row)
                if not row["session_id"] or row["effective"] != isolation(engine, row["requested"])["expected_effective"]:
                    raise ValueError("unexpected actual isolation " + str(row))
                receipt["observations"].append(row)
        if int(server.sql("SELECT COUNT(*) FROM users;", "user")) != 0:
            raise ValueError("workload check leaked user rows")
    except Exception as err:
        receipt["error"] = str(err)
        raise
    finally:
        try:
            server.close()
        finally:
            snapshot.cleanup()
            (dest / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--engine", choices=ENGINES, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--cache", type=Path, default=ROOT / "testing-results/phase-b-preparation/m2")
    args = cli.parse_args()
    qualified(args.engine, args.out, args.cache)

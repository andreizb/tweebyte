"""Exercise a single conditional edit race through the native tweet service and inspect committed rows."""
import argparse
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
from uuid import UUID
import xml.etree.ElementTree as ET

from catalog import ENGINES, ROOT
from check_fixture import IMAGES, Server, VERSION
from check_users import JDBC, JDK
from register import file_sha
from schema import migrations


def qualified(engine, dest, cache):
    dest.mkdir(parents=True, exist_ok=False)
    server = Server(engine)
    receipt = {"engine": engine, "image": IMAGES[engine], "jdk_image": JDK}
    try:
        server.start()
        server.provision("tweet")
        for sql in migrations(engine, "tweet").values():
            server.sql(sql, "tweet")
        receipt["version"] = server.sql(VERSION[engine])
        jdbc, user = [value.replace("tb_user", "tb_tweet") for value in JDBC[engine]]
        module = "backend/async/tweet-service"
        revision = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
        receipt["source_commit"] = revision
        sources = subprocess.check_output(["git", "-C", str(ROOT), "archive", revision, module,
                                           "backend/collections-jpa/src/shared", "backend/portable-search"])
        with tempfile.TemporaryDirectory(dir=dest) as work:
            checkout = Path(work).resolve()
            with tarfile.open(fileobj=io.BytesIO(sources)) as snapshot:
                snapshot.extractall(checkout, filter="data")
            cmd = ["docker", "run", "--rm", "--cpus", "1", "--memory", "1792m", "--network", "container:" + server.container,
                   "--mount", f"type=bind,src={checkout},dst=/checkout", "--mount", f"type=bind,src={cache.resolve()},dst=/root/.m2",
                   "-w", "/checkout/" + module, "-e", "MAVEN_OPTS=-Xmx640m", "-e", "TWEEBYTE_DB_ENGINE=" + engine,
                   "-e", "TWEEBYTE_TWEET_JDBC_URL=" + jdbc, "-e", "TWEEBYTE_TWEET_DB_USER=" + user,
                   "-e", "TWEEBYTE_TWEET_DB_PASSWORD", JDK, "./mvnw", "-B", "-ntp", "-Pphase-b", "-Dtest=NativeTweetDatabaseTests", "test"]
            with (dest / "functional.log").open("w") as out:
                subprocess.run(cmd, check=True, stdout=out, stderr=subprocess.STDOUT,
                               env={**os.environ, "TWEEBYTE_TWEET_DB_PASSWORD": server.password})
            suite, = (checkout / module / "target/surefire-reports").glob("TEST-*.NativeTweetDatabaseTests.xml")
            report = dest / "tests.xml"
            report.write_bytes(suite.read_bytes())
            receipt["report_sha256"] = file_sha(report)
            counts = ET.parse(report).getroot().attrib
        if any(int(counts[key]) != expected for key, expected in (("tests", 1), ("errors", 0), ("failures", 0), ("skipped", 0))):
            raise ValueError("real tweet race was skipped or failed")
        sql = """SELECT COUNT(*) FROM tweets t JOIN tweet_hashtag th ON th.tweet_id=t.id
          JOIN hashtags h ON h.id=th.hashtag_id JOIN mentions m ON m.tweet_id=t.id
          WHERE t.version=1 AND m.text='reader' AND
          ((h.text='first' AND t.content='Edited content #first @reader') OR
           (h.text='second' AND t.content='Edited content #second @reader'));"""
        if int(server.sql(sql, "tweet")) != 1:
            raise ValueError("independent SQL failed to reconcile the winning revision")
        receipt["committed_rows"] = {table: int(server.sql("SELECT COUNT(*) FROM " + table + ";", "tweet"))
                                     for table in ("tweets", "hashtags", "tweet_hashtag", "mentions")}
        if set(receipt["committed_rows"].values()) != {1}:
            raise ValueError("orphaned relations after losing transaction")
        receipt["revision"] = 1
        references = server.sql("SELECT media_id FROM tweet_media_references;", "tweet")
        observed = sorted(str(UUID(row.strip())) for row in references.splitlines() if row.strip())
        receipt["distinct_media_references"] = len(observed)
        receipt["media_reference_ids"] = observed
        if observed != ["19000000-0000-4000-8000-000000000001", "19000000-0000-4000-8000-000000000002"]:
            raise ValueError("media ownership view did not preserve both referenced IDs")
    except Exception as err:
        receipt["error"] = str(err)
        raise
    finally:
        try:
            server.close()
        finally:
            (dest / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--engine", choices=ENGINES, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--cache", type=Path, default=ROOT / "testing-results/phase-b-preparation/m2")
    args = cli.parse_args()
    qualified(args.engine, args.out, args.cache)

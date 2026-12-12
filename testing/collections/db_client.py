#!/usr/bin/env python3
"""Use the vendor's SQL client to install, reset and independently check a disposable Collections fixture."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
from uuid import UUID

from portable import TYPES, encoded_uuid, uuid_literal
from target import positive


def command(engine, *, headings=False, environ=None):
    environ = os.environ if environ is None else environ
    if engine == "postgresql":
        if not environ.get("PGSERVICE") and not environ.get("PGDATABASE"):
            raise ValueError("set PGSERVICE or PGDATABASE for the dedicated database")
        return ["psql","-X","-qAt","-v","ON_ERROR_STOP=1"], ""
    if engine in ("mysql","mariadb"):
        settings = environ["COLLECTION_CLIENT_CNF"]
        database = environ["COLLECTION_DATABASE"]
        if not re.fullmatch(r"[a-zA-Z0-9_]+",database):
            raise ValueError("use a simple fixture database identifier")
        # Headed output can contain multiline GTID sets. Keep the client's tabular escaping for those rows.
        flags = [] if headings else ["--skip-column-names","--raw"]
        return [engine, "--defaults-extra-file="+settings,"--batch",*flags,database], ""
    if engine == "sqlserver":
        intent = environ.get("TWEEBYTE_SQLCMD_INTENT")
        if intent and intent != "ReadOnly":
            raise ValueError("sqlcmd accepts ReadOnly for an explicit application intent")
        return ["sqlcmd","-S",environ["SQLCMDSERVER"],"-d",environ["SQLCMDDBNAME"],
                *(["-U",environ["SQLCMDUSER"]] if environ.get("SQLCMDUSER") else []),
                *(["-K","ReadOnly"] if intent else []),
                "-b","-h","-1","-W"], "SET NOCOUNT ON;\n"
    alias = environ["COLLECTION_ORACLE_WALLET_ALIAS"]
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+",alias):
        raise ValueError("use an Oracle wallet TNS alias")
    return ["sqlplus","-L","-S","/@"+alias], ("WHENEVER OSERROR EXIT FAILURE ROLLBACK\n"
            "WHENEVER SQLERROR EXIT FAILURE ROLLBACK\nSET HEADING OFF FEEDBACK OFF PAGESIZE 0 VERIFY OFF LINESIZE 32767\n")


def execute(engine, sql, expected=None, *, headings=False, environ=None):
    cmd, prefix = command(engine,headings=headings,environ=environ)
    tail = "\nEXIT SUCCESS\n" if engine == "oracle" else "\n"
    completed = subprocess.run(cmd,input=prefix+sql+tail,text=True,stdout=subprocess.PIPE,env=environ,check=True)
    if expected is not None:
        lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
        if lines != [str(expected)]:
            raise ValueError(f"{engine} SQL assertion failed; expected {expected}, received {lines!r}")
    return completed.stdout.rstrip("\r\n")


def scalar(engine, condition):
    return "SELECT CASE WHEN "+condition+" THEN 1 ELSE 0 END AS fixture_matches"+(" FROM dual" if engine=="oracle" else "")+";"


def custody(fixture_id):
    return "EXISTS (SELECT 1 FROM coll_fixture_identity WHERE fixture_id='"+str(UUID(str(fixture_id)))+"')"


def contents(folder):
    manifest = json.loads((folder/"manifest.json").read_text())
    if manifest["engine"] not in TYPES:
        raise ValueError("unknown fixture engine")
    for name in ("schema.sql","seed.sql","verify.sql"):
        digest = sha256()
        with (folder/name).open("rb") as stream:
            for block in iter(lambda:stream.read(1024*1024),b""):
                digest.update(block)
        if digest.hexdigest() != manifest["sha256"][name]:
            raise ValueError(f"fixture changed: {name}")
    return manifest


def run_file(engine, file):
    # Pipe through one vendor client. Archive-sized seeds never need to fit in memory.
    cmd, prefix = command(engine)
    with subprocess.Popen(cmd, stdin=subprocess.PIPE,stdout=subprocess.DEVNULL) as proc:
        try:
            proc.stdin.write(prefix.encode())
            with file.open("rb") as src:
                for block in iter(lambda:src.read(1024*1024),b""):
                    proc.stdin.write(block)
            if engine == "oracle":
                proc.stdin.write(b"\nEXIT SUCCESS\n")
        finally:
            proc.stdin.close()
        if proc.wait():
            raise ValueError(f"{engine} rejected {file.name}")


def transaction(engine, statements):
    begin = {"postgresql":"BEGIN;","mysql":"START TRANSACTION;","mariadb":"START TRANSACTION;",
             "sqlserver":"SET XACT_ABORT ON; BEGIN TRANSACTION;","oracle":""}[engine]
    return "\n".join([begin,*statements,"COMMIT;"])


def write_condition(engine, workload, writes, batch, writers):
    owner = uuid_literal(engine,1,0)
    shared = uuid_literal(engine,5,1)
    if workload in ("edit","mixed"):
        return (f"(SELECT count(*) FROM reading_shelf WHERE id={shared} AND owner_id={owner} "
                f"AND revision={writes} AND "+("title LIKE 'Edited %'" if writes else "title='Shared reading'")+")=1")
    if workload != "bookmark":
        if writes:
            raise ValueError("a read workload acknowledged a write")
        return "(SELECT count(*) FROM reading_shelf WHERE owner_id="+owner+" AND revision<>0)=0"
    if writes > writers or not 1 <= batch <= 64:
        raise ValueError("invalid batch size or more writes than available destinations")
    boxes = f"s.owner_id={owner} AND s.id<>{shared}"
    wrong = " AND ".join(f"(e.slot<>{slot} OR e.tweet_id<>{uuid_literal(engine,3,slot+1)})" for slot in range(batch))
    return (f"(SELECT count(*) FROM reading_shelf s WHERE {boxes})={writers} AND "
            f"(SELECT count(*) FROM reading_shelf s WHERE {boxes} AND s.revision=1)={writes} AND "
            f"NOT EXISTS (SELECT 1 FROM reading_shelf s WHERE {boxes} AND (s.revision NOT IN (0,1) OR "
            f"(SELECT count(*) FROM shelf_entry e WHERE e.shelf_id=s.id)<>s.revision*{batch})) AND "
            f"NOT EXISTS (SELECT 1 FROM shelf_entry e JOIN reading_shelf s ON e.shelf_id=s.id WHERE {boxes} AND {wrong})")


def validate_summary(path):
    m = json.loads(path.read_text())["metrics"]
    if m["operation_failed"]["value"] != 0 or m.get("dropped_iterations",{}).get("count",0) != 0:
        raise ValueError("k6 reported failures or dropped arrivals")
    commits = m.get("committed_writes",{}).get("count",0)
    reads = m.get("completed_reads",{}).get("count",0)
    if int(commits)!=commits or commits<0 or int(reads)!=reads or reads<0 or commits+reads!=m["iterations"]["count"] or commits+reads==0:
        raise ValueError("completed operations do not reconcile to k6 iterations")
    return int(commits)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture",required=True,type=Path)
    parser.add_argument("--fixture-id",required=True,type=UUID,help="unique UUID chosen when installing this fixture")
    actions=parser.add_subparsers(dest="action",required=True)
    for name in ("install","verify","reset-writes","verify-dataset"):
        actions.add_parser(name)
    window = actions.add_parser("verify-window")
    window.add_argument("--summary",type=Path,required=True)
    window.add_argument("--workload",choices=("lookup","page","catalog","tree","edit","bookmark","mixed"),required=True)
    window.add_argument("--batch-size",type=positive,default=4)
    for name in ("verify-row", "remove-probe", "verify-probe-removed"):
        state = actions.add_parser(name)
        state.add_argument("--receipt",type=Path,required=True)
    args = parser.parse_args()
    manifest = contents(args.fixture)
    engine = manifest["engine"]
    fence = custody(args.fixture_id)
    observed = {}
    if args.action == "install":
        run_file(engine,args.fixture/"schema.sql")
        execute(engine,"CREATE TABLE coll_fixture_identity (fixture_id varchar(36) NOT NULL PRIMARY KEY);")
        run_file(engine,args.fixture/"seed.sql")
        execute(engine,(args.fixture/"verify.sql").read_text(),1)
        execute(engine,transaction(engine,["INSERT INTO coll_fixture_identity VALUES ('"+str(args.fixture_id)+"');"]))
    execute(engine,scalar(engine,fence),1)
    if args.action == "verify-dataset":
        from db_dataset import verify
        execute(engine,(args.fixture/"verify.sql").read_text(),1)
        observed["tables"] = verify(manifest)
        observed["totalRows"] = manifest["initialRows"]
    if args.action == "verify":
        execute(engine,(args.fixture/"verify.sql").read_text(),1)
    if args.action == "reset-writes":
        owner,shared = uuid_literal(engine,1,0),uuid_literal(engine,5,1)
        execute(engine,transaction(engine,[
            f"DELETE FROM shelf_entry WHERE {fence} AND shelf_id IN (SELECT id FROM reading_shelf WHERE owner_id={owner});",
            f"UPDATE reading_shelf SET revision=0 WHERE owner_id={owner} AND {fence};",
            f"UPDATE reading_shelf SET title='Shared reading' WHERE id={shared} AND {fence};"]))
        execute(engine,scalar(engine,write_condition(engine,"bookmark",0,1,manifest["writers"])),1)
        execute(engine,scalar(engine,write_condition(engine,"edit",0,1,manifest["writers"])),1)
        observed = {"emptyInboxes":manifest["writers"],"initialSharedRevision":0,"initialSharedTitle":"Shared reading"}
    if args.action == "verify-window":
        writes = validate_summary(args.summary)
        assertion = write_condition(engine,args.workload,writes,args.batch_size,manifest["writers"])
        execute(engine,scalar(engine,assertion),1)
        observed = {"workload":args.workload,"batchSize":args.batch_size,"committedWrites":writes}
    if args.action in ("verify-row","remove-probe","verify-probe-removed"):
        receipt = json.loads(args.receipt.read_text())
        cleanup = args.action != "verify-row"
        if receipt.get("engine",engine) != engine or (receipt["status"]!="passed" and
                not (cleanup and receipt.get("probe")=="collections-visibility-v1")):
            raise ValueError("unexpected visibility receipt or database")
        row = receipt["stored"]
        key = encoded_uuid(engine,str(UUID(row["id"])))
        owner = UUID(row["ownerId"])
        title = row["title"].replace("'","''")
        revision = int(row["revision"])
        matches = (f"id={key} AND owner_id={encoded_uuid(engine,str(owner))} AND parent_id IS NULL "
                   f"AND revision={revision} AND title='{title}'")
        if not cleanup:
            execute(engine,scalar(engine,f"(SELECT count(*) FROM reading_shelf WHERE {matches})=1"),1)
        else:
            if owner.version != 4 or revision < 0 or title != f"Visibility {revision}":
                raise ValueError("only a generated visibility probe can be removed")
            if args.action == "remove-probe":
                # Preserve newer values and any collection that has acquired bookmarks or children.
                empty = (f"NOT EXISTS (SELECT 1 FROM shelf_entry WHERE shelf_id={key})")
                execute(engine,transaction(engine,[f"DELETE FROM reading_shelf WHERE {matches} AND {empty} AND {fence};"]))
            execute(engine,scalar(engine,f"NOT EXISTS (SELECT 1 FROM reading_shelf WHERE id={key})"),1)
            observed = {"probeId":row["id"],"absent":True}
    print(json.dumps({"action":args.action,"engine":engine,"fixtureId":str(args.fixture_id),"status":"passed",**observed}))


if __name__ == "__main__":
    main()

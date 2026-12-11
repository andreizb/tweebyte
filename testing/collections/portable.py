#!/usr/bin/env python3
"""Generate the native Collections service schema and deterministic data for an empty evaluation database."""
import argparse
from hashlib import sha256
from itertools import islice
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from target import PRESETS, positive

# MariaDB uses the MySQL reactive client and its binary UUID mapping in this build.
TYPES = {
    "postgresql": ("uuid","bigint","integer","varchar",""),
    "mysql": ("binary(16)","bigint","integer","varchar"," ENGINE=InnoDB"),
    "mariadb": ("binary(16)","bigint","integer","varchar"," ENGINE=InnoDB"),
    "sqlserver": ("uniqueidentifier","bigint","int","nvarchar",""),
    "oracle": ("raw(16)","number(19)","number(10)","varchar2",""),
}


def ddl(engine, *, include_tweets=True):
    uid,version,integer,text,suffix = TYPES[engine]
    def string(n):
        return f"{text}({n} CHAR)" if engine=="oracle" else f"{text}({n})"
    check = "trim(title) IS NOT NULL" if engine=="oracle" else "length(trim(title)) > 0"
    if engine=="sqlserver":
        check="len(ltrim(rtrim(title))) > 0"
    tweets = f"""CREATE TABLE tweets (
    id {uid} NOT NULL PRIMARY KEY, content {string(255)} NOT NULL
){suffix};
""" if include_tweets else ""
    return tweets + f"""CREATE TABLE reading_shelf (
    id {uid} NOT NULL PRIMARY KEY, owner_id {uid} NOT NULL, parent_id {uid},
    title {string(120)} NOT NULL, revision {version} DEFAULT 0 NOT NULL,
    CONSTRAINT coll_shelf_owner UNIQUE (id,owner_id),
    CONSTRAINT coll_shelf_parent FOREIGN KEY (parent_id,owner_id) REFERENCES reading_shelf(id,owner_id),
    CONSTRAINT coll_shelf_self CHECK (id <> parent_id),
    CONSTRAINT coll_shelf_rev CHECK (revision >= 0),
    CONSTRAINT coll_shelf_title CHECK ({check})
){suffix};
CREATE INDEX coll_owner_roots ON reading_shelf(owner_id,parent_id,id);
CREATE INDEX coll_children ON reading_shelf(parent_id,id);
CREATE TABLE shelf_entry (
    shelf_id {uid} NOT NULL, tweet_id {uid} NOT NULL, slot {integer} NOT NULL,
    CONSTRAINT coll_entry_pk PRIMARY KEY (shelf_id,tweet_id),
    CONSTRAINT coll_entry_slot UNIQUE (shelf_id,slot),
    CONSTRAINT coll_entry_bound CHECK (slot BETWEEN 0 AND 63),
    CONSTRAINT coll_entry_shelf FOREIGN KEY (shelf_id) REFERENCES reading_shelf(id) ON DELETE CASCADE,
    CONSTRAINT coll_entry_tweet FOREIGN KEY (tweet_id) REFERENCES tweets(id) ON DELETE CASCADE
){suffix};
CREATE INDEX coll_entry_tweet_ix ON shelf_entry(tweet_id);
"""


def uuid_text(kind, n):
    return f"{kind}0000000-0000-4000-8000-{n:012d}"


def encoded_uuid(engine, value):
    if engine in ("mariadb","mysql"):
        return "UNHEX('"+value.replace("-","")+"')"
    if engine=="oracle":
        return "HEXTORAW('"+value.replace("-","")+"')"
    return "'"+value+"'"


def uuid_literal(engine, kind, n):
    return encoded_uuid(engine, uuid_text(kind, n))


# Columns and UUID positions in canonical fixture order. Every table has a unique sort key.
TABLES = {
    "tweets": (("id", "content"), {0}),
    "reading_shelf": (("id", "owner_id", "parent_id", "title", "revision"), {0, 1, 2}),
    "shelf_entry": (("shelf_id", "tweet_id", "slot"), {0, 1}),
}


def model(owners, writers):
    def posts():
        for n in range(1,owners*256+1):
            yield uuid_text(3,n), f"Post {n}"
    def graph():
        for o in range(1,owners+1):
            for r in range(1,73):
                offset=(o-1)*1080+(r-1)*15
                for n in range(1,16 if r<=5 else 2):
                    parent=uuid_text(2,offset+n//2) if n>1 else None
                    yield uuid_text(2,offset+n), uuid_text(1,o), parent, f"Shelf {o}.{r}.{n}", 0
        for n in range(1,writers+1):
            yield uuid_text(4,n), uuid_text(1,0), None, f"Inbox {n}", 0
        yield uuid_text(5,1), uuid_text(1,0), None, "Shared reading", 0
    def bookmarks():
        for o in range(1,owners+1):
            for r in range(1,73):
                for n in range(1,16 if r<=5 else 2):
                    for slot in range((r+n)%5):
                        post=(o-1)*256+1+(29*r+7*n+slot)%256
                        yield uuid_text(2,(o-1)*1080+(r-1)*15+n), uuid_text(3,post), slot
    return (("tweets", posts()), ("reading_shelf", graph()), ("shelf_entry", bookmarks()))


def sql_values(engine, table, row):
    values = []
    for index, value in enumerate(row):
        if value is None:
            values.append("NULL")
        elif index in TABLES[table][1]:
            values.append(encoded_uuid(engine, value))
        elif isinstance(value, str):
            values.append("'"+value.replace("'", "''")+"'")
        else:
            values.append(str(value))
    return ",".join(values)


def canonical_line(table, row):
    return "|".join("~" if value is None else value.replace("-", "") if i in TABLES[table][1]
                    else str(value) for i, value in enumerate(row)) + "\n"


def model_digests(owners, writers):
    result = {}
    for table, records in model(owners, writers):
        digest = sha256()
        for row in records:
            digest.update(canonical_line(table, row).encode("ascii"))
        result[table] = digest.hexdigest()
    return result


def generate(engine, preset, writers, dest):
    if dest.exists():
        raise FileExistsError(dest)
    dest.parent.mkdir(parents=True,exist_ok=True)
    owners = PRESETS[preset]
    with TemporaryDirectory(dir=dest.parent) as temp:
        out=Path(temp)/"fixture"
        out.mkdir()
        (out/"schema.sql").write_text(ddl(engine))
        with (out/"seed.sql").open("w") as seed:
            begin={"postgresql":"BEGIN;","mysql":"START TRANSACTION;","mariadb":"START TRANSACTION;",
                   "sqlserver":"SET XACT_ABORT ON; BEGIN TRANSACTION;","oracle":"WHENEVER SQLERROR EXIT FAILURE ROLLBACK"}
            seed.write(begin[engine]+"\n")
            data_hashes = {}
            for name, rows in model(owners,writers):
                table = name+"("+",".join(TABLES[name][0])+")"
                digest = sha256()
                while records := list(islice(rows,80)):
                    for row in records:
                        digest.update(canonical_line(name, row).encode("ascii"))
                    batch = [sql_values(engine, name, row) for row in records]
                    if engine=="oracle":
                        seed.write("INSERT ALL\n"+"\n".join(f" INTO {table} VALUES ({v})" for v in batch)
                                   +"\nSELECT 1 FROM dual;\n")
                    else:
                        seed.write(f"INSERT INTO {table} VALUES\n"+",\n".join("("+v+")" for v in batch)+";\n")
                data_hashes[name] = digest.hexdigest()
            seed.write("COMMIT;\n")
        # A zero result is an explicit verification failure on every dialect.
        extra=" FROM dual" if engine=="oracle" else ""
        counts={"tweets":owners*256,"reading_shelf":owners*142+writers+1,"shelf_entry":owners*285}
        conditions=" AND ".join(f"(SELECT COUNT(*) FROM {table})={n}" for table,n in counts.items())
        (out/"verify.sql").write_text("SELECT CASE WHEN "+conditions+" THEN 1 ELSE 0 END AS fixture_matches"+extra+";\n")
        hashes={}
        for name in ("schema.sql","seed.sql","verify.sql"):
            digest=sha256()
            with (out/name).open("rb") as f:
                for block in iter(lambda:f.read(1024*1024),b""):
                    digest.update(block)
            hashes[name]=digest.hexdigest()
        (out/"manifest.json").write_text(json.dumps({"format":2,"dataSha256":data_hashes,"engine":engine,"preset":preset,
            "owners":owners,"writers":writers,"initialRows":counts,"sha256":hashes},indent=2,sort_keys=True)+"\n")
        out.rename(dest)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine",choices=TYPES,required=True)
    parser.add_argument("--preset",choices=PRESETS,default="sample")
    parser.add_argument("--writers",type=positive,default=1024)
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    os.umask(0o077)
    generate(args.engine,args.preset,args.writers,args.out)
    print(args.out/"manifest.json")


if __name__=="__main__":
    main()

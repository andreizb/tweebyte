#!/usr/bin/env python3
"""Install the public UI demo's matching tweet projection and shelves in a dedicated portable store."""
import argparse
from hashlib import md5
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from db_client import contents, custody, execute, run_file, scalar, transaction


def demo_id(viewer, kind, n):
    raw = f"tweebyte-collection-demo-v1/{viewer}/{kind}/{n}".encode("ascii")
    return UUID(bytes=md5(raw,usedforsecurity=False).digest())


def literal(engine, ident):
    if engine=="oracle":
        return "HEXTORAW('"+ident.hex+"')"
    if engine in ("mariadb","mysql"):
        return "UNHEX('"+ident.hex+"')"
    return "CAST('"+str(ident)+"' AS "+("uuid" if engine=="postgresql" else "uniqueidentifier")+")"


def install(folder, fixture_id, viewer):
    manifest = contents(folder)
    engine, owners = manifest["engine"],manifest["owners"]
    guard=custody(fixture_id)
    execute(engine,scalar(engine,guard),1)
    def key(kind,n):
        return literal(engine,demo_id(viewer,kind,n))
    def author(n):
        return literal(engine,viewer) if n==1 else key("author",n)
    def posts():
        for n in range(1,owners*256+1):
            yield (key("tweet",n),f"'Collection demo post {n}'")
    def shelves():
        for o in range(1,owners+1):
            for n in range(1,8):
                parent=key("shelf",(o-1)*7+n//2) if n>1 else "NULL"
                title="'Weekend reading'" if n==1 else f"'Reading list {n}'"
                yield (key("shelf",(o-1)*7+n),author(o),parent,title,"0")
    def entries():
        for o in range(1,owners+1):
            for n in range(1,8):
                for slot in range(3):
                    yield (key("shelf",(o-1)*7+n),key("tweet",(o-1)*256+n*4+slot+1),str(slot))
    stages=[("tweets",("id","content"),("id",),posts()),
            ("reading_shelf",("id","owner_id","parent_id","title","revision"),("id",),shelves()),
            ("shelf_entry",("shelf_id","tweet_id","slot"),("shelf_id","tweet_id"),entries())]
    with TemporaryDirectory() as tmp:
        path=Path(tmp)/"demo.sql"
        begin=transaction(engine,[]).removesuffix("COMMIT;")
        with path.open("w") as stream:
            stream.write(begin)
            for table,cols,keys,rows in stages:
                columns=",".join(cols)
                joined=" AND ".join("t."+name+"=d."+name for name in keys)
                while batch:=list(islice(rows,60)):
                    lines=["SELECT "+",".join(v+" "+c for v,c in zip(values,cols,strict=True))
                           +(" FROM dual" if engine=="oracle" else "") for values in batch]
                    stream.write(f"INSERT INTO {table}({columns}) SELECT {columns} FROM ("
                                 +" UNION ALL ".join(lines)+f") d WHERE {guard} AND NOT EXISTS "
                                 +f"(SELECT 1 FROM {table} t WHERE {joined});\n")
            stream.write("COMMIT;\n")
        run_file(engine,path)
    # Check that the signed-in owner can browse its seeded root and three cards with the exact IDs in the feed.
    root=key("shelf",1)
    wanted=",".join(key("tweet",n) for n in (5,6,7))
    execute(engine,scalar(engine,f"(SELECT count(*) FROM reading_shelf WHERE id={root} AND owner_id={author(1)})=1 "
            f"AND (SELECT count(*) FROM shelf_entry WHERE shelf_id={root} AND tweet_id IN ({wanted}))=3"),1)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture",type=Path,required=True)
    parser.add_argument("--fixture-id",type=UUID,required=True)
    parser.add_argument("--owner",type=UUID,required=True)
    args=parser.parse_args()
    install(args.fixture,args.fixture_id,args.owner)
    print("Portable demo projection verified.")

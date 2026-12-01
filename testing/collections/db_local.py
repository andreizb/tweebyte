#!/usr/bin/env python3
"""Start a disposable Collections application and PostgreSQL, MySQL or MariaDB on loopback."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import time
from urllib.error import URLError
from uuid import uuid4

from db_client import custody, scalar
from oracle import shelf
from portable import generate
from replica_probe import exchange
from target import PRESETS, ROOT, positive, write_json

ENGINES=("postgresql","mysql","mariadb")
STACKS=("quarkus-orm","jpa","loom","spring")


def connection(engine, stack):
    port=5432 if engine=="postgresql" else 3306
    scheme="mysql" if engine=="mariadb" and stack=="quarkus-orm" else engine
    prefix="jdbc:" if stack in ("jpa","loom") else "r2dbc:" if stack=="spring" else ""
    return f"{prefix}{scheme}://db:{port}/collections"


def initialize(area, args):
    settings=area/"settings.json"
    if settings.exists():
        info=json.loads(settings.read_text())
        if args.action!="down" and (info["engine"],info["preset"],info["writers"])!=(args.engine,args.preset,args.writers):
            raise ValueError("use a new project for a different engine or dataset")
        return info
    info={"engine":args.engine,"preset":args.preset,"writers":args.writers,"fixtureId":str(uuid4())}
    write_json(settings,info)
    return info


def stage(area, info):
    directory=area/"fixture"
    if not directory.exists():
        generate(info["engine"],info["preset"],info["writers"],directory)
    init=area/"init"
    init.mkdir(exist_ok=True)
    init.chmod(0o755)
    for name,file in (("01-schema.sql","schema.sql"),("02-seed.sql","seed.sql")):
        path=init/name
        if not path.exists():
            os.link(directory/file,path)
        path.chmod(0o644)
    password=area/"app-password"
    admin=area/"admin-password"
    for path in (password,admin):
        if not path.exists():
            with path.open("x") as stream:
                stream.write(secrets.token_hex(32))
    sql="CREATE TABLE coll_fixture_identity (fixture_id varchar(36) NOT NULL PRIMARY KEY);\n"
    sql+="INSERT INTO coll_fixture_identity VALUES ('"+info["fixtureId"]+"');\n"
    if info["engine"]=="postgresql":
        secret=password.read_text()
        if not re.fullmatch(r"[a-f0-9]{64}",secret):
            raise ValueError("invalid project credential file")
        sql+="CREATE ROLE collections LOGIN PASSWORD '"+secret+"';\n"
        sql+="GRANT USAGE ON SCHEMA public TO collections;\n"
        sql+="GRANT SELECT,INSERT,UPDATE,DELETE ON tweets,reading_shelf,shelf_entry TO collections;\n"
        sql+="GRANT SELECT ON coll_fixture_identity TO collections;\n"
    path=init/"03-custody.sql"
    path.write_text(sql)
    path.chmod(0o644)
    return directory,init,password.read_text(),admin.read_text()


def assert_sql(compose, env, engine, sql):
    if engine=="postgresql":
        client=["psql","-XqAt","-v","ON_ERROR_STOP=1","-U","postgres","-d","collections"]
    else:
        prefix="MYSQL" if engine=="mysql" else "MARIADB"
        client=["sh","-ec",'export MYSQL_PWD="$'+prefix+'_PASSWORD"; exec '+engine+
                ' --protocol=tcp -h127.0.0.1 -ucollections -Dcollections --batch --skip-column-names']
    value=subprocess.check_output(compose+["exec","-T","db",*client],input=sql,text=True,cwd=ROOT,env=env)
    if value.strip()!="1":
        raise ValueError("native SQL fixture assertion failed")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("up","down","config"))
    parser.add_argument("--engine",choices=ENGINES,required=True)
    parser.add_argument("--stack",choices=STACKS,default="quarkus-orm")
    parser.add_argument("--project",required=True)
    parser.add_argument("--preset",choices=PRESETS,default="sample")
    parser.add_argument("--writers",type=positive,default=1024)
    parser.add_argument("--port",type=positive,default=9192)
    parser.add_argument("--db-port",type=positive,default=25433)
    args=parser.parse_args()
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,20}",args.project) or max(args.port,args.db_port)>65535 or args.port==args.db_port:
        parser.error("choose a short lowercase project name and two distinct TCP ports")
    os.umask(0o077)
    area=ROOT/"testing-results"/"portable-local"/args.project
    if args.action=="down" and not area.exists():
        return
    area.mkdir(parents=True,exist_ok=True)
    with (area/"lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        info=initialize(area,args)
        fixture,init,secret,admin=stage(area,info)
        engine=info["engine"]
        env={**os.environ,"COLLECTION_ENGINE":engine,"COLLECTION_DB_URL":connection(engine,args.stack),"DB_USER":"collections",
             "DB_PASSWORD":secret,"COLLECTION_ADMIN_PASSWORD":admin,"COLLECTION_INIT_DIR":str(init),"SERVICE_PRIVATE_IP":"127.0.0.1",
             "COLLECTION_PORT":str(args.port),"COLLECTION_DB_PORT":str(args.db_port),"COLLECTION_POOL_SIZE":"16",
             "COLLECTION_STORAGE_PROBE":"true","COLLECTION_THREADS":"virtual" if args.stack=="loom" else "platform",
             "COLLECTION_PLATFORM_THREADS":"16","COLLECTION_UUID_TYPE":"UUID" if engine=="postgresql" else "BINARY"}
        base=["docker","compose","--project-directory",".","-p","twportable-"+args.project,"-f","deployment/collections/portable.yml"]
        if args.stack!="quarkus-orm":
            overlay="portable-r2dbc" if args.stack=="spring" else "portable-jpa"
            base+=["-f","deployment/collections/"+overlay+".yml"]
        base+=["-f","deployment/collections/local-"+engine+".yml"]
        if args.action in ("config","down"):
            subprocess.run(base+(["config","--quiet"] if args.action=="config" else ["down"]),cwd=ROOT,env=env,check=True)
            return
        subprocess.run(base+["up","-d","--build","--wait"],cwd=ROOT,env=env,check=True)
        assert_sql(base,env,engine,scalar(engine,custody(info["fixtureId"])))
        marker=area/"initialized.json"
        if not marker.exists():
            assert_sql(base,env,engine,(fixture/"verify.sql").read_text())
            write_json(marker,{"fixtureId":info["fixtureId"],"verifiedInitialCounts":True})
        expected=shelf(1,1)
        endpoint="127.0.0.1:"+str(args.port)
        for _ in range(120):
            try:
                status,row,_=exchange(endpoint,"GET","/shelves/"+expected["id"])
                if status==200 and row==expected:
                    print("http://"+endpoint+"/collections")
                    print(f"Fixture {info['fixtureId']} in {fixture}")
                    return
            except (OSError,URLError):
                pass
            time.sleep(1)
        raise ValueError("Collections failed its seeded HTTP check; inspect the project containers")


if __name__=="__main__":
    main()

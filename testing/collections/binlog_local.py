"""Initialize a disposable file/position replica before loading the public Collections fixture on its primary."""
import re
import subprocess
import time

from target import ROOT


def client(compose, env, engine, service, *, sql=None, path=None, headings=False):
    key="MARIADB_ROOT_PASSWORD" if engine=="mariadb" else "MYSQL_ROOT_PASSWORD"
    # The CLI must escape embedded newlines in GTID sets to preserve one row per channel.
    args="--batch" if headings else "--batch --raw --skip-column-names"
    script='export MYSQL_PWD="$'+key+'"; exec '+engine+' --protocol=socket -uroot '+args+' collections'
    cmd=compose+["exec","-T",service,"sh","-ec",script]
    if path:
        with path.open("rb") as stream:
            subprocess.run(cmd,stdin=stream,stdout=subprocess.DEVNULL,check=True,cwd=ROOT,env=env)
        return ""
    return subprocess.check_output(cmd,input=sql+"\n",text=True,cwd=ROOT,env=env).rstrip("\r\n")


def writer_position(compose, env, engine):
    query="SHOW BINLOG STATUS;" if engine=="mariadb" else "SHOW BINARY LOG STATUS;"
    return parse_position(client(compose,env,engine,"db",sql=query))


def parse_position(output):
    values=output.split("\t")
    if len(values)<2 or not re.fullmatch(r"[a-zA-Z0-9._-]+",values[0]) or not values[1].isdigit():
        raise ValueError("primary did not report a binary log and position")
    return values[0],int(values[1])


def replica_status(compose, env, engine):
    return parse_channel(client(compose,env,engine,"standby",sql="SHOW REPLICA STATUS;",headings=True))


def parse_channel(output):
    lines=output.splitlines()
    if not lines or (len(lines)==1 and "_Host" in lines[0] and "_Running" in lines[0]):
        return {}
    if len(lines)!=2:
        raise ValueError("expected one disposable replication channel")
    return dict(zip(lines[0].split("\t"),lines[1].split("\t"),strict=True))


def bootstrap(compose, env, engine, init, area):
    db=lambda side,sql:client(compose,env,engine,side,sql=sql)
    maria=engine=="mariadb"
    source="Master" if maria else "Source"
    thread="Slave" if maria else "Replica"
    state=replica_status(compose,env,engine)
    if not state:
        # Never reposition an existing dataset at the current end of a new source.
        tables="SELECT count(*) FROM information_schema.tables WHERE table_schema='collections';"
        if db("db",tables)!="0" or db("standby",tables)!="0":
            raise ValueError("bootstrapping a new channel requires two empty project databases")
        name,position=writer_position(compose,env,engine)
        stream=(area/"stream-password").read_text()
        if not re.fullmatch(r"[a-f0-9]{64}" if maria else r"[a-f0-9]{32}",stream):
            raise ValueError("invalid project streaming credential")
        if maria:
            change=(f"CHANGE MASTER TO MASTER_HOST='db',MASTER_USER='collections_stream',MASTER_PASSWORD='{stream}',"
                    f"MASTER_LOG_FILE='{name}',MASTER_LOG_POS={position},MASTER_USE_GTID=no; START SLAVE;")
        else:
            change=(f"CHANGE REPLICATION SOURCE TO SOURCE_HOST='db',SOURCE_USER='collections_stream',SOURCE_PASSWORD='{stream}',"
                    f"SOURCE_LOG_FILE='{name}',SOURCE_LOG_POS={position},GET_SOURCE_PUBLIC_KEY=1; START REPLICA;")
        db("standby",change)
    for _ in range(60):
        state=replica_status(compose,env,engine)
        if state.get(source+"_Host")!="db":
            raise ValueError("unexpected upstream host in the disposable replication channel")
        if state.get(thread+"_IO_Running")=="Yes" and state.get(thread+"_SQL_Running")=="Yes":
            break
        time.sleep(1)
    else:
        raise ValueError("replication I/O and SQL threads did not both start")
    installed=db("db","SELECT count(*) FROM information_schema.tables WHERE table_schema='collections' AND table_name='coll_fixture_identity';")
    if installed=="0":
        for path in sorted(init.glob("*.sql")):
            client(compose,env,engine,"db",path=path)
    elif installed!="1":
        raise ValueError("unexpected fixture identity table count")
    name,position=writer_position(compose,env,engine)
    wait="MASTER_POS_WAIT" if maria else "SOURCE_POS_WAIT"
    applied=db("standby",f"SELECT {wait}('{name}',{position},60);")
    if not applied.isdigit():
        raise ValueError("standby did not apply the primary's recorded position")
    if db("standby","SELECT @@global.read_only;")!="1":
        raise ValueError("the replica is accepting ordinary writes")

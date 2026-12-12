#!/usr/bin/env python3
"""Sample replication directly on the selected database server using an operator SQL client."""
import argparse
from functools import partial
import json
import os
from pathlib import Path
import time

from db_client import execute
from portable import TYPES

POSTGRES = {
    "primary": """SELECT pg_current_wal_flush_lsn(), application_name, state, sync_state, sent_lsn,
                      write_lsn,flush_lsn,replay_lsn,pg_wal_lsn_diff(pg_current_wal_lsn(),replay_lsn)
                  FROM pg_stat_replication ORDER BY application_name;""",
    "standby": """SELECT status,slot_name,written_lsn,flushed_lsn,latest_end_lsn,
                         pg_last_wal_replay_lsn(),pg_last_xact_replay_timestamp()
                  FROM pg_stat_wal_receiver;""",
}
SQLSERVER = """SELECT ar.replica_server_name,ars.role_desc,drs.synchronization_state_desc,
                      ar.availability_mode_desc,drs.last_hardened_lsn,drs.last_redone_lsn,
                      drs.log_send_queue_size,drs.redo_queue_size
               FROM sys.dm_hadr_database_replica_states drs
               JOIN sys.availability_replicas ar ON ar.replica_id=drs.replica_id
               JOIN sys.dm_hadr_availability_replica_states ars ON ars.replica_id=drs.replica_id
               WHERE drs.group_database_id=(SELECT group_database_id FROM sys.databases WHERE database_id=DB_ID())
               ORDER BY ar.replica_server_name;"""
ORACLE = {
    "primary": """SELECT dest_id,status,type,recovery_mode,synchronization_status,archived_seq#,applied_seq#
                  FROM v$archive_dest_status WHERE type='PHYSICAL' AND status='VALID';""",
    "standby": """SELECT name,value,unit,time_computed,datum_time FROM v$dataguard_stats
                  WHERE name IN ('transport lag','apply lag') ORDER BY name;""",
}


def snapshot(engine, side, environ=None, sql_client=None):
    client = sql_client or execute
    query = client if environ is None else partial(client, environ=environ)
    evidence = {"engine":engine,"endpoint":side,"timeNs":time.time_ns()}
    if engine=="postgresql":
        evidence["server"] = query(engine,"SELECT version(), pg_is_in_recovery(),system_identifier FROM pg_control_system();")
        evidence["replication"] = query(engine,POSTGRES[side])
    elif engine in ("mariadb","mysql"):
        position = "@@global.gtid_binlog_pos,@@global.gtid_slave_pos" if engine=="mariadb" else "@@global.server_uuid,@@global.gtid_executed"
        evidence["server"] = query(engine,f"SELECT version(),@@global.server_id,@@global.read_only,{position};")
        if side=="standby":
            report = query(engine,"SHOW REPLICA STATUS;",headings=True).splitlines()
            if len(report)!=2:
                raise ValueError(f"{engine} needs exactly one configured replication channel")
            fields = dict(zip(report[0].split("\t"),report[1].split("\t"),strict=True))
            allowed={"Source_UUID","Source_Server_Id","Master_Server_Id","Replica_IO_Running","Replica_SQL_Running",
                     "Slave_IO_Running","Slave_SQL_Running","Seconds_Behind_Source","Seconds_Behind_Master",
                     "Read_Source_Log_Pos","Exec_Source_Log_Pos","Read_Master_Log_Pos","Exec_Master_Log_Pos",
                     "Retrieved_Gtid_Set","Executed_Gtid_Set","Gtid_IO_Pos","Last_IO_Errno","Last_SQL_Errno"}
            evidence["replication"] = {key:value for key,value in fields.items() if key in allowed}
            prefix = "Slave" if engine=="mariadb" else "Replica"
            if any(fields.get(prefix+"_"+thread+"_Running")!="Yes" for thread in ("IO","SQL")):
                raise ValueError(f"{engine} replica I/O and SQL threads must both be running")
        else:
            evidence["replication"]=query(engine,"SHOW BINLOG STATUS;" if engine=="mariadb" else "SHOW BINARY LOG STATUS;")
    elif engine=="sqlserver":
        evidence["server"]=query(engine,"SELECT @@SERVERNAME,SERVERPROPERTY('ProductVersion'),"+monitored_database(environ)+
                                  ",sys.fn_hadr_is_primary_replica("+monitored_database(environ)+");")
        evidence["replication"]=query(engine,SQLSERVER.replace("DB_ID()", "DB_ID("+monitored_database(environ)+")"))
    else:
        evidence["server"]=query(engine,"SELECT db_unique_name,database_role,open_mode,protection_mode FROM v$database;")
        evidence["replication"]=query(engine,ORACLE[side])
    return evidence


# Only native client endpoint selectors are accepted in the private standby settings.
CLIENT_KEYS = {
    "postgresql": {"PGHOST","PGPORT","PGDATABASE","PGUSER","PGSERVICE","PGSERVICEFILE","PGPASSFILE",
                   "PGSSLMODE","PGSSLROOTCERT","PGSSLCERT","PGSSLKEY","PGSSLCRL"},
    "mysql": {"COLLECTION_CLIENT_CNF","COLLECTION_DATABASE"},
    "mariadb": {"COLLECTION_CLIENT_CNF","COLLECTION_DATABASE"},
    "oracle": {"COLLECTION_ORACLE_WALLET_ALIAS","TNS_ADMIN"},
    "sqlserver": {"SQLCMDSERVER","SQLCMDDBNAME","SQLCMDUSER","COLLECTION_WITNESS_DATABASE","TWEEBYTE_SQLCMD_INTENT"},
}


def standby_environment(engine, path):
    return client_environment(engine, json.loads(path.read_text()))


def client_environment(engine, options):
    if not isinstance(options, dict) or not options or not options.keys() <= CLIENT_KEYS[engine]:
        raise ValueError("invalid standby native-client settings")
    if any(not isinstance(value, str) or not value.strip() for value in options.values()):
        raise ValueError("standby native-client settings require nonempty strings")
    env = dict(os.environ)
    if engine == "postgresql" and "PGSERVICE" not in options and ("PGHOST" in options or "PGPORT" in options):
        env.pop("PGSERVICE", None)
    env.update(options)
    return env


def monitored_database(env):
    name = (os.environ if env is None else env).get("COLLECTION_WITNESS_DATABASE")
    return "N'"+name.replace("'", "''")+"'" if name else "DB_NAME()"


def identity(engine, env=None, sql_client=None):
    if engine == "postgresql":
        sql = """SELECT concat_ws('|', pg_is_in_recovery()::int,system_identifier,
                    (SELECT count(*) FROM pg_stat_replication),
                    (SELECT count(*) FROM pg_stat_replication WHERE state='streaming'),
                    (SELECT count(*) FROM pg_stat_wal_receiver WHERE status='streaming'))
                 FROM pg_control_system();"""
        names = ("readOnly","cluster","senders","streaming","receivers")
    elif engine in ("mysql", "mariadb"):
        server = "@@global.server_uuid" if engine == "mysql" else "@@global.server_id"
        sql = f"""SELECT concat(if(@@global.read_only,1,0),'|',@@global.server_id,'|',{server},'|',
                    (SELECT count(*) FROM information_schema.processlist WHERE command LIKE 'Binlog Dump%'),'|',
                    (SELECT count(*) FROM information_schema.user_privileges WHERE privilege_type='PROCESS'
                     AND grantee=concat(quote(substring_index(current_user(),'@',1)),'@',
                                        quote(substring_index(current_user(),'@',-1)))));"""
        names = ("readOnly","serverId","serverUuid","senders","canSeeSenders")
    elif engine == "sqlserver":
        db = monitored_database(env)
        sql = f"""SELECT concat(coalesce(convert(varchar(1),sys.fn_hadr_is_primary_replica(d.name)),'-'),'|',
                    coalesce(convert(varchar(36),d.group_database_id),'-'),'|',
                    (SELECT count(*) FROM sys.dm_hadr_database_replica_states r
                     JOIN sys.dm_hadr_availability_replica_states a ON r.replica_id=a.replica_id
                     WHERE r.group_database_id=d.group_database_id AND r.is_suspended=0 AND
                     r.synchronization_state IN (1,2) AND a.connected_state_desc='CONNECTED'
                     AND a.role_desc='SECONDARY'),'|',CONVERT(nvarchar(128),SERVERPROPERTY('ServerName')))
                  FROM sys.databases d WHERE d.name={db};"""
        names = ("primary","groupDatabase","applying","serverName")
    else:
        sql = """SELECT database_role||'|'||dbid||'|'||upper(db_unique_name)||'|'||
                    nvl((SELECT listagg(upper(db_unique_name),',') WITHIN GROUP (ORDER BY dest_id)
                         FROM v$archive_dest_status WHERE type='PHYSICAL' AND status='VALID'),'-')||'|'||
                    (SELECT count(*) FROM v$managed_standby WHERE process='MRP0' AND
                         status IN ('APPLYING_LOG','WAIT_FOR_LOG'))
                 FROM v$database;"""
        names = ("role","databaseId","uniqueName","targets","applyProcesses")
    values = (sql_client or execute)(engine, sql, environ=env).strip().split("|")
    if len(values) != len(names) or any(not v.strip() for v in values):
        raise ValueError(f"{engine} returned incomplete topology identity")
    return dict(zip(names, (v.strip() for v in values), strict=True))


def require_topology(engine, primary, standby=None):
    p = primary["identity"]
    s = standby["identity"] if standby else None
    if engine == "postgresql":
        good = p["readOnly"] == "0" and (p["senders"] == "0" if not s else
                p["senders"] == p["streaming"] == "1" and s["receivers"] == s["readOnly"] == "1"
                and s["cluster"] == p["cluster"])
    elif engine in ("mysql", "mariadb"):
        good = p["canSeeSenders"] == "1" and p["readOnly"] == "0" and p["senders"] == ("1" if s else "0")
        if s:
            channel = standby["replication"]
            source = channel.get("Source_Server_Id", channel.get("Master_Server_Id"))
            good = (good and s["readOnly"] == "1" and s["serverId"] != p["serverId"] and source == p["serverId"]
                    and (engine != "mysql" or channel.get("Source_UUID") == p["serverUuid"]))
    elif engine == "sqlserver":
        good = (p["groupDatabase"] == "-" and p["primary"] == "-") if not s else (
                p["groupDatabase"] != "-" and p["primary"] == "1" and s["primary"] == "0"
                and p["groupDatabase"] == s["groupDatabase"] and p["applying"] == s["applying"] == "1")
        if s and ("serverName" in p or "serverName" in s):
            good = good and bool(p.get("serverName") and s.get("serverName") and p["serverName"] != s["serverName"])
    else:
        good = p["role"] == "PRIMARY" and (p["targets"] == "-" if not s else
                s["role"] == "PHYSICAL STANDBY" and p["targets"] == s["uniqueName"] != p["uniqueName"]
                and p["databaseId"] == s["databaseId"] and s["applyProcesses"] == "1")
    if not good:
        raise ValueError(f"{engine} native roles, channel or replication activity differ from the selected topology")


def activity(engine, env):
    # Cumulative native counters. Recording each side at both boundaries preserves resets and server scope.
    if engine == "postgresql":
        sql = """SELECT datname,stats_reset,xact_commit,xact_rollback,blks_read,blks_hit,temp_bytes,
                        deadlocks,blk_read_time,blk_write_time FROM pg_stat_database WHERE datname=current_database();"""
    elif engine in ("mariadb","mysql"):
        sql = """SHOW GLOBAL STATUS WHERE Variable_name IN
                 ('Questions','Threads_connected','Innodb_buffer_pool_reads','Innodb_buffer_pool_read_requests',
                  'Innodb_data_read','Innodb_data_written','Bytes_received','Bytes_sent','Uptime');"""
    elif engine == "sqlserver":
        sql = "SELECT file_id,num_of_reads,num_of_bytes_read,num_of_writes,num_of_bytes_written,io_stall_read_ms," \
              "io_stall_write_ms FROM sys.dm_io_virtual_file_stats(DB_ID("+monitored_database(env)+"),NULL) ORDER BY file_id;"
    else:
        sql = """SELECT name,value FROM v$sysstat WHERE name IN
                 ('physical read total bytes','physical write total bytes','redo size','DB time',
                  'CPU used by this session','user commits','user rollbacks') ORDER BY name;"""
    rows = execute(engine, sql, environ=env)
    if not rows.strip():
        raise ValueError(f"{engine} returned no native activity counters")
    return rows


def topology_sample(engine, standby_env=None):
    pair = {}
    endpoints = [("primary",None)] if standby_env is None else [("primary",None),("standby",standby_env)]
    for side, env in endpoints:
        entry = snapshot(engine, side, env) if standby_env is not None else {"timeNs":time.time_ns()}
        entry["identity"] = identity(engine, env)
        entry["activity"] = activity(engine, env)
        pair[side] = entry
    require_topology(engine, pair["primary"], pair.get("standby"))
    return pair


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine",choices=TYPES,required=True)
    parser.add_argument("--side",choices=("primary","standby"),required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    os.umask(0o077)
    with args.output.open("x") as out:
        json.dump(snapshot(args.engine,args.side),out,indent=2,sort_keys=True)
        out.write("\n")


if __name__=="__main__":
    main()

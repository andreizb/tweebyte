#!/usr/bin/env python3
"""Sample replication directly on the selected database server using an operator SQL client."""
import argparse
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
               WHERE drs.database_id=DB_ID() ORDER BY ar.replica_server_name;"""
ORACLE = {
    "primary": """SELECT dest_id,status,type,recovery_mode,synchronization_status,archived_seq#,applied_seq#
                  FROM v$archive_dest_status WHERE type='PHYSICAL' AND status='VALID';""",
    "standby": """SELECT name,value,unit,time_computed,datum_time FROM v$dataguard_stats
                  WHERE name IN ('transport lag','apply lag') ORDER BY name;""",
}


def snapshot(engine, side):
    evidence = {"engine":engine,"endpoint":side,"timeNs":time.time_ns()}
    if engine=="postgresql":
        evidence["server"] = execute(engine,"SELECT version(), pg_is_in_recovery(),system_identifier FROM pg_control_system();")
        evidence["replication"] = execute(engine,POSTGRES[side])
    elif engine in ("mariadb","mysql"):
        position = "@@global.gtid_binlog_pos,@@global.gtid_slave_pos" if engine=="mariadb" else "@@global.server_uuid,@@global.gtid_executed"
        evidence["server"] = execute(engine,f"SELECT version(),@@global.server_id,@@global.read_only,{position};")
        if side=="standby":
            raw=execute(engine,"SHOW REPLICA STATUS\\G\n")
            allowed={"Source_UUID","Source_Server_Id","Master_Server_Id","Replica_IO_Running","Replica_SQL_Running",
                     "Slave_IO_Running","Slave_SQL_Running","Seconds_Behind_Source","Seconds_Behind_Master",
                     "Read_Source_Log_Pos","Exec_Source_Log_Pos","Read_Master_Log_Pos","Exec_Master_Log_Pos",
                     "Retrieved_Gtid_Set","Executed_Gtid_Set","Gtid_IO_Pos","Last_IO_Errno","Last_SQL_Errno"}
            evidence["replication"]={key.strip():v.strip() for line in raw.splitlines() if ":" in line
                                     for key,v in [line.split(":",1)] if key.strip() in allowed}
        else:
            evidence["replication"]=execute(engine,"SHOW BINLOG STATUS;" if engine=="mariadb" else "SHOW BINARY LOG STATUS;")
    elif engine=="sqlserver":
        evidence["server"]=execute(engine,"SELECT @@SERVERNAME,SERVERPROPERTY('ProductVersion'),DB_NAME(),sys.fn_hadr_is_primary_replica(DB_NAME());")
        evidence["replication"]=execute(engine,SQLSERVER)
    else:
        evidence["server"]=execute(engine,"SELECT db_unique_name,database_role,open_mode,protection_mode FROM v$database;")
        evidence["replication"]=execute(engine,ORACLE[side])
    return evidence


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

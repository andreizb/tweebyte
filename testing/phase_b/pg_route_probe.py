"""Verify the live PostgreSQL synchronous pair using read-only monitoring queries before a run or resume."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import urlsplit, urlunsplit

from catalog import ROLES


IDENTITY = """SELECT json_build_object(
 'cluster',(pg_control_system()).system_identifier::text, 'database',current_database(),
 'address',host(inet_server_addr()), 'port',inet_server_port(), 'version',current_setting('server_version_num'),
 'recovery',pg_is_in_recovery(), 'read_only',current_setting('transaction_read_only'),
 'client_tls',(SELECT version FROM pg_stat_ssl WHERE pid=pg_backend_pid() AND ssl),
"""
PRIMARY = IDENTITY + """
 'synchronous_names',current_setting('synchronous_standby_names'), 'flush',pg_current_wal_flush_lsn()::text,
 'senders',(SELECT coalesce(json_agg(json_build_object(
   'address',host(r.client_addr),'state',r.state,'sync',r.sync_state,'tls',s.version,
   'slot',p.slot_name)), '[]'::json)
   FROM pg_stat_replication r LEFT JOIN pg_stat_ssl s ON s.pid=r.pid AND s.ssl
   LEFT JOIN pg_replication_slots p ON p.active_pid=r.pid AND p.slot_type='physical'
   WHERE r.application_name='tweebyte_standby'))"""
STANDBY = IDENTITY + """
 'name',current_setting('cluster_name'), 'replay',pg_last_wal_replay_lsn()::text,
 'pause',pg_get_wal_replay_pause_state(),
 'receiver',(SELECT json_build_object('state',status,'slot',slot_name) FROM pg_stat_wal_receiver))"""


def psql(endpoint, sql, *, prefix=(), env=None):
    uri = urlsplit(endpoint["jdbc"].removeprefix("jdbc:"))
    if uri.scheme != "postgresql" or uri.username is not None or not uri.hostname or not uri.path.strip("/"):
        raise ValueError("the PostgreSQL verification endpoint must be a credential-free service URL")
    uri = urlunsplit(uri._replace(query="sslmode=verify-full&application_name=tweebyte-routing-verifier&connect_timeout=5"))
    try:
        run = subprocess.run([*prefix, "psql", "-XqAtw", "-v", "ON_ERROR_STOP=1", "-d", uri], input=sql + ";\n",
                             text=True, capture_output=True, timeout=15, env=env)
    except subprocess.TimeoutExpired as error:
        raise ValueError("the PostgreSQL routing probe timed out at " + endpoint["jdbc"]) from error
    if run.returncode:
        raise ValueError("PostgreSQL routing probe failed: " + run.stderr.strip())
    return json.loads(run.stdout)


def wal_position(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9A-F]{1,8}/[0-9A-F]{1,8}", value):
        raise ValueError("PostgreSQL returned an invalid WAL position")
    segment, offset = value.split("/")
    return int(segment, 16) * 2**32 + int(offset, 16)


def verify(primary, standby, stores):
    for row, name in ((primary, "primary"), (standby, "standby")):
        database = urlsplit(stores[name]["jdbc"].removeprefix("jdbc:")).path.lstrip("/")
        if (row["database"] != database or not row["address"] or not row["port"]
                or not (row["client_tls"] or "").startswith("TLS")):
            raise ValueError(f"{name} verification connection reached a different database or lacks TLS")
    if (primary["recovery"] is not False or primary["synchronous_names"] != "tweebyte_standby" or len(primary["senders"]) != 1
            or standby["recovery"] is not True or standby["read_only"] != "on" or standby["name"] != "tweebyte_standby"
            or not re.fullmatch(r"\d+", primary["cluster"]) or primary["cluster"] != standby["cluster"]
            or (primary["address"], primary["port"]) == (standby["address"], standby["port"])
            or primary["database"] != standby["database"] or primary["version"] != standby["version"]):
        raise ValueError("the endpoints do not identify the single registered synchronous PostgreSQL pair")
    sender, receiver = primary["senders"][0], standby["receiver"] or {}
    same_slot = bool(sender.get("slot") and sender["slot"] == receiver.get("slot"))
    if (sender["state"] != "streaming" or sender["sync"] != "sync" or not (sender["tls"] or "").startswith("TLS")
            or receiver.get("state") != "streaming" or not (sender["address"] == standby["address"] or same_slot)
            or standby["pause"] != "not paused"):
        raise ValueError("the configured reader is not actively replaying the primary's synchronous TLS stream")
    return max(0, wal_position(primary["flush"]) - wal_position(standby["replay"]))


def probe(plan, query=psql, timeout=20):
    if plan["engine"] != "postgresql" or plan["database_topology"] != "primary-standby" or plan.get("postgresql_replication_ack") != "remote_apply":
        raise ValueError("this live check requires the synchronous PostgreSQL pair")
    evidence = {}
    for role in ROLES:
        stores = plan["stores"][role]
        primary = query(stores["primary"], PRIMARY)
        until = time.monotonic() + timeout
        while True:
            standby = query(stores["standby"], STANDBY)
            remaining = verify(primary, standby, stores)
            if remaining == 0:
                break
            if time.monotonic() >= until:
                raise ValueError(f"{role} standby has {remaining} bytes left to replay to the verification fence")
            time.sleep(0.25)
        evidence[role] = {"primary": primary, "standby": standby, "remaining_bytes": remaining}
    return evidence


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--plan", type=Path, required=True)
    args = cli.parse_args()
    try:
        print(json.dumps(probe(json.loads(args.plan.read_bytes())), indent=2))
    except (OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        cli.exit(2, f"{error}\n")

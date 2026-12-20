"""Verify an encrypted row-binlog channel and all service tables on a disposable MySQL or MariaDB pair."""
from hashlib import sha256
from ipaddress import ip_address
import json
import os
import re
import secrets
import subprocess
import time

from catalog import ROLES
from check_fixture import IMAGES, Server, VERSION
from check_gateway_collections import docker, store_log
from binlog_local import parse_channel, parse_position


def install_tls(server, directory, member=None):
    server_cert = "postgres-standby" if member == "standby" else "postgres"
    paths = {"ca.crt": "ca.pem", server_cert + ".crt": "server.pem", server_cert + ".key": "server.key"}
    docker("exec", server.container, "mkdir", "-p", "/etc/tweebyte-pki")
    for src, dest in paths.items():
        docker("cp", str(directory / src), server.container + ":/etc/tweebyte-pki/" + dest)
    docker("exec", server.container, "chown", "-R", "mysql:mysql", "/etc/tweebyte-pki")
    docker("exec", server.container, "chmod", "600", "/etc/tweebyte-pki/server.key")
    settings = ["[mysqld]", "ssl-ca=/etc/tweebyte-pki/ca.pem", "ssl-cert=/etc/tweebyte-pki/server.pem",
                "ssl-key=/etc/tweebyte-pki/server.key"]
    if member:
        settings.extend(["server-id=" + ("2" if member == "standby" else "1"), "log-bin=tweebyte-bin",
                         "binlog-format=ROW", "skip-name-resolve=ON"])
    if member == "standby":
        settings += ["relay-log=tweebyte-relay", "performance-schema=ON", "performance-schema-hosts-size=128"]
    config = directory / ("tweebyte-" + (member or "ssl") + ".cnf")
    config.write_text("\n".join(settings) + "\n")
    docker("cp", str(config), server.container + ":/etc/mysql/conf.d/tweebyte-ssl.cnf")
    docker("restart", server.container)
    for _ in range(90):
        try:
            if server.sql("SELECT @@ssl_cert;") == "/etc/tweebyte-pki/server.pem":
                return
        except RuntimeError:
            pass
        time.sleep(1)
    raise ValueError(f"{server.engine} {member or 'server'} did not activate its TLS certificate")


def position(primary):
    query = "SHOW BINLOG STATUS;" if primary.engine == "mariadb" else "SHOW BINARY LOG STATUS;"
    return parse_position(primary.sql(query))


def channel(standby):
    env = {**os.environ, "MYSQL_PWD": standby.password}
    command = ["docker", "exec", "-i", "-e", "MYSQL_PWD", standby.container, standby.engine, "--batch",
               "--protocol=SOCKET", "-uroot"]
    # Empty trailing fields are part of the server's tabular replication status.
    return parse_channel(subprocess.check_output(command, input="SHOW REPLICA STATUS;\n", text=True, env=env))


def application_sessions(standby):
    sql = ("SELECT HOST,TOTAL_CONNECTIONS,CURRENT_CONNECTIONS FROM performance_schema.hosts "
           "WHERE HOST IS NOT NULL AND HOST NOT IN ('localhost','127.0.0.1','::1') ORDER BY HOST;")
    result = {}
    for line in standby.sql(sql).splitlines():
        host, sessions, active = line.split("\t")
        result[str(ip_address(host))] = {"sessions": int(sessions), "active": int(active)}
    return result


def credential_sql(server, statement, secret):
    try:
        server.sql(statement)
    except RuntimeError as err:
        raise ValueError(str(err).replace(secret, "[redacted]")) from None


def network_address(container, network):
    interfaces = json.loads(docker("inspect", "-f", "{{json .NetworkSettings.Networks}}", container))
    addresses = [data["IPAddress"] for name, data in interfaces.items() if network in (name, data["NetworkID"])]
    if len(addresses) != 1:
        raise ValueError("the database container lacks a distinct address on the application network")
    return str(ip_address(addresses[0]))


def capture_reader(standby, primary, network):
    source_ip = network_address(primary.container, network)
    password = secrets.token_hex(16)
    credential_sql(standby, f"CREATE USER 'tb_witness'@'{source_ip}' IDENTIFIED BY '{password}' REQUIRE SSL;", password)
    tls = ["--ssl-verify-server-cert"] if standby.engine == "mariadb" else ["--ssl-mode=VERIFY_IDENTITY"]
    command = ["docker", "exec", "-i", "-e", "MYSQL_PWD", primary.container, standby.engine, "--batch",
               "--skip-column-names", "--protocol=TCP", "-utb_witness", *tls]
    env = {**os.environ, "MYSQL_PWD": password}
    peer_ip = network_address(standby.container, network)
    ca = "/etc/tweebyte-pki/ca.pem"
    failures = {}
    for label, host, trust in (("hostname", peer_ip, ca), ("issuer", "user-service-standby", "/etc/ssl/certs/ca-certificates.crt")):
        result = subprocess.run([*command, "-h" + host, "--ssl-ca=" + trust], input="SELECT 1;\n",
                                env=env, text=True, capture_output=True)
        if not result.returncode or not re.search(r"ERROR 2026\b.*(?:certificate|verif(?:y|ication)|validation|mismatch)", result.stderr, re.I):
            reason = result.stderr.strip().replace(password, "[redacted]") if result.returncode else "connection succeeded"
            raise ValueError(f"{standby.engine} standby {label} control did not reject the certificate: {reason[:400]}")
        failures[label] = 2026
    before = application_sessions(standby).get(source_ip, {}).get("sessions", 0)
    value = subprocess.check_output([*command, "-huser-service-standby", "--ssl-ca=" + ca],
                                    input="SELECT @@global.server_id;\nSHOW SESSION STATUS LIKE 'Ssl_cipher';\n", env=env, text=True)
    if not re.fullmatch(r"2\nSsl_cipher\t[A-Za-z0-9_-]+\s*", value):
        raise ValueError("the TLS verifier did not connect to the expected encrypted standby")
    for _ in range(20):
        after = application_sessions(standby).get(source_ip)
        if after == {"sessions": before + 1, "active": 0}:
            return {"source_ip": source_ip, "before": before, "after": after["sessions"], "standby_server_id": 2,
                    "cipher": value.strip().split("\t")[1], "rejected_certificates": failures}
        time.sleep(0.1)
    raise ValueError("the standby connection register did not observe the separate TLS verifier")


def start_standby(stack, primary, edge, dest):
    engine = primary.engine
    standby = Server(engine, primary.memory_mib)
    stack.callback(standby.close)
    standby.start()
    stack.callback(store_log, standby.container, dest / (engine + "-standby.log"))
    aliases = [arg for role in ROLES for arg in ("--alias", role + "-service-standby")]
    docker("network", "connect", *aliases, edge.network, standby.container)
    stack.callback(docker, "network", "disconnect", edge.network, standby.container)
    install_tls(standby, edge.tls, "standby")
    for role in ROLES:
        standby.provision(role)
    password = secrets.token_hex(16)
    address = network_address(standby.container, edge.network)
    credential_sql(primary, f"CREATE USER 'tb_replay'@'{address}' IDENTIFIED BY '{password}' REQUIRE SSL;\n"
                   f"GRANT REPLICATION SLAVE ON *.* TO 'tb_replay'@'{address}';", password)
    filename, offset = position(primary)
    maria = engine == "mariadb"
    field = "MASTER" if maria else "SOURCE"
    statement = "CHANGE MASTER TO " if maria else "CHANGE REPLICATION SOURCE TO "
    values = {"HOST": "'user-service-db'", "USER": "'tb_replay'", "PASSWORD": "'" + password + "'",
              "LOG_FILE": "'" + filename + "'", "LOG_POS": str(offset), "SSL": "1",
              "SSL_CA": "'/etc/tweebyte-pki/ca.pem'", "SSL_VERIFY_SERVER_CERT": "1"}
    if maria:
        values["USE_GTID"] = "no"
    change = statement + ", ".join(field + "_" + k + "=" + v for k, v in values.items())
    credential_sql(standby, change + (";\nSTART SLAVE;" if maria else ";\nSTART REPLICA;"), password)
    control = capture_reader(standby, primary, edge.network)
    standby.sql("SET GLOBAL read_only=ON;" if maria else "SET GLOBAL super_read_only=ON;")
    return standby, control


def replay(primary, standby):
    maria = primary.engine == "mariadb"
    peer, thread = ("Master", "Slave") if maria else ("Source", "Replica")
    filename, offset = position(primary)
    deadline = time.monotonic() + 60
    while True:
        data = channel(standby)
        if data.get(thread + "_IO_Running") == "Yes" and data.get(thread + "_SQL_Running") == "Yes":
            break
        if time.monotonic() >= deadline or any(data.get("Last_" + kind + "_Errno", "0") != "0" for kind in ("IO", "SQL")):
            raise ValueError("the binlog channel did not start both threads, IO/SQL error numbers " +
                             str([data.get("Last_IO_Errno"), data.get("Last_SQL_Errno")]))
        time.sleep(0.25)
    if (data.get(peer + "_Host") != "user-service-db" or data.get(peer + "_SSL_Allowed") != "Yes"
            or data.get(peer + "_SSL_Verify_Server_Cert") != "Yes" or data.get(peer + "_Server_Id") != "1"):
        raise ValueError("the binlog channel did not verify the named primary and its certificate")
    wait = "MASTER_POS_WAIT" if maria else "SOURCE_POS_WAIT"
    waited = standby.sql(f"SELECT {wait}('{filename}',{offset},60);")
    if not waited.isdigit():
        raise ValueError(f"the standby did not execute {filename} through byte {offset}")
    after = channel(standby)
    file_key, pos_key = "Relay_" + peer + "_Log_File", "Exec_" + peer + "_Log_Pos"
    if (after.get(thread + "_IO_Running") != "Yes" or after.get(thread + "_SQL_Running") != "Yes"
            or not after.get(pos_key, "").isdigit()):
        raise ValueError("the standby did not report its executed source position")
    target_file = re.fullmatch(r"(.+)\.(\d+)", filename)
    executed_file = re.fullmatch(r"(.+)\.(\d+)", after.get(file_key, ""))
    if not target_file or not executed_file or target_file[1] != executed_file[1]:
        raise ValueError("the executed position belongs to a different source log")
    executed_position = int(after[pos_key])
    if (int(executed_file[2]), executed_position) < (int(target_file[2]), offset):
        raise ValueError("the executed binlog position is behind the primary fence")
    return {"primary_file": filename, "primary_position": offset, "previous_file": data[file_key],
            "previous_position": int(data[pos_key]), "executed_file": after[file_key], "executed_position": executed_position,
            "events_waited": int(waited), "remaining_bytes_to_fence": 0, "source_server_id": 1,
            "receiver_running": True, "applier_running": True, "verified_tls_hostname": "user-service-db"}


def fingerprints(db, role):
    columns = db.sql("SELECT c.TABLE_NAME,c.COLUMN_NAME FROM information_schema.columns c "
                     "JOIN information_schema.tables t ON t.TABLE_SCHEMA=c.TABLE_SCHEMA AND t.TABLE_NAME=c.TABLE_NAME "
                     "WHERE c.TABLE_SCHEMA=DATABASE() AND t.TABLE_TYPE='BASE TABLE' ORDER BY c.TABLE_NAME,c.ORDINAL_POSITION;", role)
    tables = {}
    for line in columns.splitlines():
        table, col = line.split("\t")
        if not all(re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*", x) for x in (table, col)):
            raise ValueError("unexpected service-owned SQL identifier")
        tables.setdefault(table, []).append(col)
    if not tables:
        raise ValueError(role + " has no service-owned tables")
    result = {}
    for table, names in tables.items():
        # Nulls have a separate marker. Non-null values use their complete binary SQL representation.
        cells = ",".join(f"IF(`{col}` IS NULL,'N',SHA2(CAST(`{col}` AS BINARY),256))" for col in names)
        hashes = db.sql(f"SET time_zone='+00:00';\nSELECT SHA2(CONCAT_WS('|',{cells}),256) AS h FROM `{table}` ORDER BY h;", role)
        digest = sha256()
        rows = hashes.splitlines()
        for value in rows:
            if not re.fullmatch(r"[0-9a-f]{64}", value):
                raise ValueError("invalid row fingerprint for " + table)
            digest.update(bytes.fromhex(value))
        result[table] = {"columns": names, "rows": len(rows), "row_set_sha256": digest.hexdigest()}
    return result


def verify_passive(primary, standby, initial):
    final = application_sessions(standby)
    if not initial or final != initial or any(v["active"] for v in final.values()):
        raise ValueError("a passive standby served an unexpected remote application connection")
    if primary.sql("SELECT @@server_id,@@global.read_only,@@binlog_format;") != "1\t0\tROW":
        raise ValueError("the source did not use row-based logging on the writable server")
    if standby.sql("SELECT @@server_id,@@global.read_only;") != "2\t1" or primary.container == standby.container:
        raise ValueError("the two servers did not have distinct writable and read-only roles")
    primary_version, standby_version = (db.sql(VERSION[primary.engine]) for db in (primary, standby))
    if primary_version != standby_version:
        raise ValueError("the primary and standby report different configured server versions")
    result = {"primary_container": primary.container, "standby_container": standby.container,
              "primary_version": primary_version, "standby_version": standby_version, "standby_image": IMAGES[primary.engine],
              "standby_remote_sessions_before": initial, "standby_remote_sessions_after": final,
              "replay": replay(primary, standby), "data": {}}
    for role in ROLES:
        result["data"][role] = fingerprints(primary, role)
        if result["data"][role] != fingerprints(standby, role):
            raise ValueError(role + " independently observed committed rows differ after replay")
    return result

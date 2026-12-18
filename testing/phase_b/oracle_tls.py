"""Install and observe a TLS listener on a disposable Oracle server."""
from hashlib import sha256
from ipaddress import ip_interface
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import time
from urllib.request import urlopen

from catalog import ROLES, ROOT
from check_gateway_collections import docker, mount
from check_users import JDK
from plan import urls
from register import file_sha


VERSION = "23.26.4.0.0"
PKI_SHA256 = "d84b0dbb6880b1eef71f9271ce245b76e4d1df36baa72daf10f1bf1d490c8ae4"


def oracle_pki():
    name = f"oraclepki-{VERSION}.jar"
    cache = ROOT / "testing-results/phase-b-preparation/oracle-tcps-tools"
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / name
    if not target.is_file():
        url = f"https://repo.maven.apache.org/maven2/com/oracle/database/security/oraclepki/{VERSION}/{name}"
        with urlopen(url, timeout=30) as source:
            data = source.read()
        if sha256(data).hexdigest() != PKI_SHA256:
            raise ValueError("the Oracle wallet utility differs from its pinned digest")
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as copy:
            copy.write(data)
        Path(copy.name).replace(target)
    if file_sha(target) != PKI_SHA256:
        raise ValueError("the cached Oracle wallet utility differs from its pinned digest")
    return target


def pem_wallet(directory, certificate):
    directory.mkdir()
    shutil.copyfile(certificate, directory / "cwallet.pem")
    return directory


def observe_logins(server):
    # This fixture-only trigger records real workload connections without issuing queries on their pools.
    server.sql("""CREATE TABLE tb_fixture_logins (login_name VARCHAR2(128), address VARCHAR2(64), protocol VARCHAR2(16));
CREATE TRIGGER tb_fixture_logon AFTER LOGON ON DATABASE
BEGIN
  IF ora_login_user IN ('TB_USER','TB_TWEET','TB_INTERACTION') THEN
    INSERT INTO tb_fixture_logins VALUES (ora_login_user, SYS_CONTEXT('USERENV','IP_ADDRESS'),
                                         SYS_CONTEXT('USERENV','NETWORK_PROTOCOL'));
  END IF;
END;
/""")


def application_sessions(server, network, container, role):
    if role not in ROLES:
        raise ValueError("unknown service role for the Oracle transport check")
    connections = json.loads(docker("network", "inspect", network))[0]["Containers"]
    address = ip_interface(connections[container]["IPv4Address"]).ip
    result = server.sql(f"SELECT LOWER(protocol)||'|'||COUNT(*) FROM tb_fixture_logins "
                        f"WHERE login_name='TB_{role.upper()}' AND address='{address}' GROUP BY protocol;")
    counts = {k: int(v) for k, v in (row.split("|") for row in result.splitlines())}
    if set(counts) != {"tcps"} or counts["tcps"] < 1:
        raise ValueError(f"{role} needs observed TCPS connections to its own schema, got {counts}")
    return counts


def stock_controls(container, trusted, unrelated, env, out):
    source = Path(__file__).with_name("oracle") / "TransportProbe.java"
    command = [*container, *mount(source, "/probe/TransportProbe.java"), *mount(trusted, "/tls/issued"),
               *mount(unrelated, "/tls/unrelated"), JDK, "java", "-Xmx256m", "-cp", "/bundle/app.jar:/bundle/lib/*",
               "/probe/TransportProbe.java"]
    results = {}
    for label, host, mode, wallet, failure in (
            ("valid", "database", "VERIFY_FULL", "/tls/issued", None),
            ("alias-ca", "alternate", "VERIFY_CA", "/tls/issued", None),
            ("wrong-host", "alternate", "VERIFY_FULL", "/tls/issued", "ORA-17965:"),
            ("wrong-root", "database", "VERIFY_FULL", "/tls/unrelated", r"PKIX path|unable to find valid certification path|ORA-29024:")):
        target = urls("oracle", {"host": host, "schema": "TB_TWEET", "database": "FREEPDB1"}, {"mode": mode, "trust_path": wallet})
        for driver in ("jdbc", "r2dbc"):
            result = subprocess.run([*command, target[driver]], env=env, text=True, capture_output=True, timeout=60)
            output = (result.stdout + result.stderr).replace(env["DB_PASSWORD"], "[redacted]")
            path = out / f"{driver}-{label}.log"
            path.write_text(output)
            if failure:
                if not result.returncode or not re.search(failure, output, re.IGNORECASE):
                    raise ValueError(f"{driver} failed the {label} certificate control; see {path.name}")
            elif result.returncode or "TRANSPORT\ttcps\tTB_TWEET" not in output.splitlines():
                raise ValueError(f"{driver} did not observe the secure workload session; see {path.name}")
            results.setdefault(driver, {})[label] = {"outcome": "rejected" if failure else "tcps", "log_sha256": file_sha(path)}
    return {"probe_sha256": file_sha(source), "drivers": results}


def install(server, certificates, work):
    root = Path(work) / "oracle-tcps"
    root.mkdir()
    password = "Tb9-" + secrets.token_urlsafe(24)
    env = {**os.environ, "TWEEBYTE_FIXTURE_WALLET_PASSWORD": password}
    (root / "server").mkdir()
    subprocess.run(["openssl", "pkcs12", "-export", "-inkey", str(certificates / "postgres.key"),
                    "-in", str(certificates / "postgres.crt"), "-certfile", str(certificates / "ca.crt"),
                    "-out", str(root / "identity.p12"), "-passout", "env:TWEEBYTE_FIXTURE_WALLET_PASSWORD"], env=env, check=True)
    make_wallets = """
        wallet() { java -cp /oraclepki.jar oracle.security.pki.textui.OraclePKITextUI wallet "$@"; }
        wallet create -wallet /work/server -pwd "$TWEEBYTE_FIXTURE_WALLET_PASSWORD" -auto_login
        wallet import_pkcs12 -wallet /work/server -pwd "$TWEEBYTE_FIXTURE_WALLET_PASSWORD" \
                -pkcs12file /work/identity.p12 -pkcs12pwd "$TWEEBYTE_FIXTURE_WALLET_PASSWORD"
        test -s /work/server/cwallet.sso
    """
    result = subprocess.run(["docker", "run", "--rm", "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}",
                    *mount(oracle_pki(), "/oraclepki.jar"), "--mount", f"type=bind,src={root.resolve()},dst=/work",
                    "-e", "TWEEBYTE_FIXTURE_WALLET_PASSWORD", JDK, "sh", "-ec", make_wallets],
                   env=env, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError("Oracle fixture wallet creation failed: " + (result.stdout + result.stderr).replace(password, "[redacted]"))
    cid = server.container
    docker("cp", str(root / "server"), cid + ":/tmp/tweebyte-server-wallet")
    docker("exec", "-u", "0", cid, "chown", "-R", "oracle:oinstall", "/tmp/tweebyte-server-wallet")
    listener = """LISTENER=(DESCRIPTION_LIST=(DESCRIPTION=
        (ADDRESS=(PROTOCOL=IPC)(KEY=EXTPROC_FOR_FREE))
        (ADDRESS=(PROTOCOL=TCP)(HOST=0.0.0.0)(PORT=1521))
        (ADDRESS=(PROTOCOL=TCPS)(HOST=0.0.0.0)(PORT=2484))))
DEFAULT_SERVICE_LISTENER=FREE
"""
    wallet = "WALLET_LOCATION=(SOURCE=(METHOD=FILE)(METHOD_DATA=(DIRECTORY=/tmp/tweebyte-server-wallet)))\nTLS_CLIENT_AUTHENTICATION=FALSE\n"
    docker("exec", "-i", cid, "sh", "-ec", 'cat > "${TNS_ADMIN:-$ORACLE_HOME/network/admin}/listener.ora"', data=listener + wallet)
    docker("exec", "-i", cid, "sh", "-ec", 'cat >> "${TNS_ADMIN:-$ORACLE_HOME/network/admin}/sqlnet.ora"', data="\n" + wallet)
    for action in ("stop", "start"):
        try:
            docker("exec", cid, "lsnrctl", action)
        except subprocess.CalledProcessError as error:
            raise RuntimeError(f"Oracle listener {action} failed: {error.output}") from error
    docker("exec", "-i", cid, "sqlplus", "-s", "/", "as", "sysdba",
           data="WHENEVER SQLERROR EXIT FAILURE\nALTER SYSTEM REGISTER;\nEXIT\n")
    deadline = time.monotonic() + 60
    while True:
        try:
            if server.sql("SELECT 1 FROM dual;") == "1":
                break
        except RuntimeError:
            pass
        if time.monotonic() >= deadline:
            raise RuntimeError("FREEPDB1 did not register after the Oracle TLS listener restarted")
        time.sleep(1)

"""Check the seeded rows directly in deterministic order using each vendor's native client."""
from hashlib import sha256
import subprocess

from db_client import command
from portable import TABLES, model_digests, uuid_text


def key_sql(engine, column):
    if engine in ("mysql", "mariadb"):
        return f"lower(hex({column}))"
    if engine == "oracle":
        return f"lower(rawtohex({column}))"
    return f"lower(replace(cast({column} as varchar(36)),'-',''))"


def projection(engine, table):
    names, keys = TABLES[table]
    fields = []
    for index, name in enumerate(names):
        if index in keys:
            fields.append(f"coalesce({key_sql(engine, name)},'~')")
        elif name in ("revision", "slot"):
            number = "char" if engine in ("mysql", "mariadb") else "varchar(32)"
            fields.append(f"cast({name} as {number})")
        else:
            fields.append(name)
    if engine in ("mysql", "mariadb", "sqlserver"):
        line = "concat(" + ",'|',".join(fields) + ",'|#')"
    else:
        line = "||'|'||".join(fields) + "||'|#'"
    key = key_sql(engine, names[0])
    kinds = (3,) if table == "tweets" else (2, 4, 5)
    prefixes = [uuid_text(kind, 0).replace("-", "")[:20] for kind in kinds]
    where = " OR ".join(f"{key} LIKE '{prefix}%'" for prefix in prefixes)
    order = key + (",slot" if table == "shelf_entry" else "")
    return f"SELECT {line} FROM {table} WHERE {where} ORDER BY {order};"


def read_table(engine, table):
    cmd, prefix = command(engine)
    tail = "\nEXIT SUCCESS\n" if engine == "oracle" else "\n"
    digest, count = sha256(), 0
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as client:
        try:
            client.stdin.write((prefix + projection(engine, table) + tail).encode("ascii"))
            client.stdin.close()
            for raw in client.stdout:
                line = raw.rstrip()
                if not line:
                    continue
                if not line.endswith(b"|#"):
                    raise ValueError(f"{engine} returned an incomplete canonical {table} record")
                digest.update(line[:-2] + b"\n")
                count += 1
        except BaseException:
            client.kill()
            raise
        if client.wait():
            raise ValueError(f"{engine} could not read canonical {table} records")
    return count, digest.hexdigest()


def verify(fixture):
    expected = fixture.get("dataSha256") or model_digests(fixture["owners"], fixture["writers"])
    observed = {}
    for table in TABLES:
        count, digest = read_table(fixture["engine"], table)
        if count != fixture["initialRows"][table] or digest != expected[table]:
            raise ValueError(f"{table} fixture mismatch: observed {count} rows with SHA-256 {digest}")
        observed[table] = {"rows": count, "sha256": digest}
    return observed

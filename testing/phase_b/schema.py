"""Render the existing service migrations for a fresh database of the selected engine."""
from base64 import b64decode
from hashlib import sha256
from pathlib import Path
import re
import sys
import zlib

from catalog import ENGINES, ROLES, ROOT
from search_index import migration as search_index

sys.path.insert(0, str(ROOT / "testing/collections"))
from portable import ddl as collection_ddl, encoded_uuid

# Only the non-PostgreSQL application migrations use serialized media lists.
# The blocking hosts select an engine-specific ORM mapping. Reactive hosts need their own codecs.
TYPES = {
    "oracle": ("RAW(16)", "NUMBER(19)", "BOOLEAN", "TIMESTAMP(6)", "BLOB", "CLOB"),
    "sqlserver": ("uniqueidentifier", "bigint", "bit", "datetime2(6)", "varbinary(max)", "nvarchar(max)"),
    "mysql": ("binary(16)", "bigint", "boolean", "datetime(6)", "longblob", "json"),
    "mariadb": ("binary(16)", "bigint", "boolean", "datetime(6)", "longblob", "json"),
}
AVATAR = "00000000-0000-0000-0000-000000000000"


def canonical(role, name):
    suffix = f"{role}-service/src/main/resources/db/migration/{name}"
    base = ROOT / "backend/async" / suffix
    data = base.read_bytes()
    if data != (ROOT / "backend/reactive" / suffix).read_bytes():
        raise ValueError(f"{role} migration diverges between stacks: {name}")
    return data.decode()


def avatar_sql(engine, source):
    size, checksum, payload = re.search(
        r"'image/jpeg',\s*(\d+),\s*(\d+),\s*TIMESTAMP '[^']+',\s*decode\('([^']+)',\s*'base64'\)",
        source, re.I).groups()
    blob = b64decode(payload, validate=True)
    if len(blob) != int(size) or zlib.crc32(blob) != int(checksum):
        raise ValueError("the application avatar failed its canonical length or CRC32 check")
    return asset_sql(engine, AVATAR, "image/jpeg", blob, "1970-01-01 00:00:00")


def asset_sql(engine, asset, content_type, blob, created):
    uid = encoded_uuid(engine, asset)
    cols = "media_assets (id,content_type,size_bytes,checksum,created_at,data)"
    ts = f"TIMESTAMP '{created}'" if engine in ("oracle", "postgresql") else f"'{created}'"
    args = f"{uid},'{content_type}',{len(blob)},{zlib.crc32(blob)},{ts}"
    if engine == "oracle":
        blocks = [blob[i:i + 900] for i in range(0, len(blob), 900)]
        writes = "\n".join(f"  DBMS_LOB.WRITEAPPEND(asset,{len(b)},HEXTORAW('{b.hex()}'));" for b in blocks)
        return (f"DECLARE asset BLOB;\nBEGIN\n  INSERT INTO {cols} VALUES ({args},EMPTY_BLOB()) "
                f"RETURNING data INTO asset;\n{writes}\nEND;\n/\n")
    if engine == "postgresql":
        binary = f"decode('{blob.hex()}','hex')"
    elif engine == "sqlserver":
        chunks = [blob[i:i + 512] for i in range(0, len(blob), 512)]
        writes = "\n".join("SET @asset = @asset + 0x" + part.hex() + ";" for part in chunks)
        return (f"DECLARE @asset varbinary(max) = 0x;\n{writes}\n"
                f"INSERT INTO {cols} VALUES ({args},@asset);\nGO\n")
    else:
        binary = f"UNHEX('{blob.hex()}')"
    return f"INSERT INTO {cols} VALUES ({args},{binary});\n"


def v1(engine, role):
    source = canonical(role, "V1__baseline.sql")
    if engine == "postgresql":
        return source
    uid, number, boolean, instant, blob_type, media_type = TYPES[engine]
    statements = re.sub(r"(?m)^\s*--[^\n]*", "", source)
    if role == "user":
        statements, marker, _ = statements.partition("INSERT INTO media_assets")
        if not marker:
            raise ValueError("canonical avatar insert missing")
    statements = re.sub(r"(?m)^CREATE EXTENSION [^;]+;|^CREATE INDEX [^;]+ USING gin [^;]+;", "", statements)
    statements = statements.replace(" IF NOT EXISTS", "")
    statements = statements.replace("UUID[]", media_type)
    for old, new in (("UUID", uid), ("BIGINT", number), ("BOOLEAN", boolean), ("TIMESTAMP", instant), ("BYTEA", blob_type)):
        statements = re.sub(r"\b" + old + r"\b", new, statements)
    if engine == "oracle":
        statements = re.sub(r"VARCHAR\((\d+)\)", r"VARCHAR2(\1 CHAR)", statements)
    if engine == "sqlserver":
        statements = statements.replace("VARCHAR(", "nvarchar(")
        # SQL Server rejects cascading referential actions on a self-referencing table.
        statements = statements.replace("REFERENCES media_assets (id) ON DELETE SET NULL\n);",
                                        "REFERENCES media_assets (id)\n);", 1)
    if engine in ("mysql", "mariadb"):
        statements = statements.replace("\n);", "\n) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;")
    if role == "user":
        if engine == "sqlserver":
            statements += """
GO
CREATE TRIGGER media_assets_unlink ON media_assets INSTEAD OF DELETE AS
BEGIN
    SET NOCOUNT ON;
    UPDATE child SET source_media_id=NULL FROM media_assets child JOIN deleted d ON d.id=child.source_media_id;
    DELETE asset FROM media_assets asset JOIN deleted d ON d.id=asset.id;
END;
GO
"""
        statements += "\n" + avatar_sql(engine, source)
    return "\n".join(line for line in statements.splitlines() if line.strip()) + "\n"


def media_references(engine, role, migration):
    if engine == "postgresql":
        return canonical(role, migration)
    tables = [("tweets", "tweet")] if role == "tweet" else [("replies", "reply"), ("retweets", "retweet")]
    views = []
    for table, singular in tables:
        if engine == "sqlserver":
            body = f"SELECT DISTINCT CONVERT(nvarchar(36), ref.value) AS media_id FROM {table} src CROSS APPLY OPENJSON(src.media_ids) ref WHERE ref.type=1"
        else:
            text_type = "VARCHAR2(36)" if engine == "oracle" else "VARCHAR(36)"
            body = (f"SELECT DISTINCT ref.media_id FROM {table} src, "
                    f"JSON_TABLE(src.media_ids, '$[*]' COLUMNS (media_id {text_type} PATH '$')) ref "
                    "WHERE ref.media_id IS NOT NULL")
        views.append(f"CREATE VIEW {singular}_media_references AS\n{body};\n")
    return ("GO\n" if engine == "sqlserver" else "").join(views)


def migrations(engine, role):
    if engine not in ENGINES or role not in ROLES:
        raise ValueError("unknown application migration target")
    files = {"V1__baseline.sql": v1(engine, role)}
    if engine == "oracle" and role == "user":
        # Oracle stores the profile's empty string as NULL.
        files["V2__empty_profile_biography.sql"] = "ALTER TABLE users MODIFY (biography NULL);\n"
    if engine == "sqlserver" and role == "user":
        files["V2__case_sensitive_user_names.sql"] = """SET XACT_ABORT ON;
BEGIN TRANSACTION;
ALTER TABLE users DROP CONSTRAINT uq_users_user_name;
ALTER TABLE users ALTER COLUMN user_name nvarchar(255) COLLATE Latin1_General_100_BIN2 NOT NULL;
ALTER TABLE users ADD CONSTRAINT uq_users_user_name UNIQUE (user_name);
COMMIT TRANSACTION;
"""
    if role == "tweet":
        pg = canonical(role, "V2__reading_shelves.sql")
        files["V2__reading_shelves.sql"] = pg if engine == "postgresql" else collection_ddl(engine, include_tweets=False)
    names = {"tweet": "V3__tweet_media_references.sql", "interaction": "V2__interaction_media_references.sql"}
    if role in names:
        files[names[role]] = media_references(engine, role, names[role])
    if role == "tweet" and engine != "postgresql":
        files["V4__tweet_search_index.sql"] = search_index(engine, TYPES[engine][0])
    return files


def write_migrations(engine, root):
    digests = {}
    for role in ROLES:
        folder = root / role / "migration"
        folder.mkdir(parents=True)
        for name, sql in migrations(engine, role).items():
            data = sql.encode()
            (folder / name).write_bytes(data)
            digests[f"{role}/migration/{name}"] = sha256(data).hexdigest()
    return digests

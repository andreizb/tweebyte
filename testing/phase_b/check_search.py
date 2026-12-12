"""Verify search scoring against PostgreSQL and index consistency on disposable real database servers."""
import argparse
from base64 import b64encode
import json
from pathlib import Path
import random
import subprocess

from catalog import ENGINES, ROOT
from check_fixture import IMAGES, Server, VERSION
from check_users import JDK
from fixture import sql_text
from schema import encoded_uuid, migrations


def gram_key(token):
    return int(token[2:], 16) if token.startswith("0x") and len(token) == 8 else int.from_bytes(token.encode("ascii"), "big")


def corpus():
    cases = [("", ""), ("---", "words"), ("a", "a-a"), ("qxvmark", "a QXVMARK record"),
             ("qxvmark", "abcqxvmarkxyz"), ("qxvmark", "qxv mark"), ("qxvmark", "qxvma"),
             ("word", "two words"), ("repeat", "REPEAT, REPEAT!"), ("ab-ab", "ab ab"),
             ("François", "Un françois ici"), ("școală", "ȘCOALĂ"), ("Ωμέγα", "ωμέγα"),
             ("東京", "猫と東京"), ("e\u0301", "é"), ("👋", "🙂"), ("42", "street 42"),
             ("straße", "STRASSE"), ("İ", "I"), ("A12", "A12"), ("Ab-a", "ab-a"),
             ("Repeat", "Repeat"), ("Change 42", "Change 42"), ("naïve", "naïve"),
             ("abcd", "abc"), ("abcd", "ab"), ("za" * 50, "az" * 60)]
    rng = random.Random(217)
    for _ in range(120):
        term = "".join(rng.choices("abcab 0-", k=rng.randrange(1, 15)))
        text = "".join(rng.choices("abcab 0-", k=rng.randrange(1, 28)))
        cases.append((term, text))
    return cases


def reference(dest):
    cases = corpus()
    server = Server("postgresql")
    try:
        server.start()
        server.provision("tweet")
        server.sql("CREATE EXTENSION IF NOT EXISTS pg_trgm;", "tweet")
        literals = ",\n".join(f"({i},{sql_text(q)},{sql_text(t)})" for i, (q, t) in enumerate(cases))
        observed = server.sql(f"""WITH inputs(i,q,t) AS (VALUES {literals})
            SELECT json_build_array(i,show_trgm(q),word_similarity(q,t),q <% t)
            FROM inputs ORDER BY i;""", "tweet")
        actual = [json.loads(line) for line in observed.splitlines()]
        if [row[0] for row in actual] != list(range(len(cases))):
            raise ValueError("the reference server did not return every search case")
        keys = {}
        with (dest / "scores.tsv").open("w") as out:
            for (q, t), (_, tokens, score, matched) in zip(cases, actual):
                keys[q] = sorted(gram_key(token) for token in tokens)
                out.write("\t".join((b64encode(q.encode()).decode(), b64encode(t.encode()).decode(),
                                     ",".join(map(str, keys[q])), str(score), str(matched).lower())) + "\n")
        metadata = server.sql("""SELECT word_similarity('a','a');
            SELECT json_build_object('server',version(),'extension',extversion,
                'threshold',current_setting('pg_trgm.word_similarity_threshold'),
                'encoding',current_setting('server_encoding'),'ctype',datctype)
            FROM pg_extension CROSS JOIN pg_database
            WHERE extname='pg_trgm' AND datname=current_database();""", "tweet")
        provenance = json.loads(metadata.splitlines()[-1])
        provenance["image"] = IMAGES["postgresql"]
        if float(provenance["threshold"]) != 0.6:
            raise ValueError(f"unexpected PostgreSQL word-similarity threshold in {provenance}")
        return keys, provenance, len(cases)
    finally:
        server.close()


def index_case(engine, keys):
    server = Server(engine)
    try:
        server.start()
        server.provision("tweet")
        migration = migrations(engine, "tweet")
        index = migration.pop("V4__tweet_search_index.sql")
        for ddl in migration.values():
            server.sql(ddl, "tweet")
        post = encoded_uuid(engine, "60000000-0000-4000-8000-0000000000aa")
        who = encoded_uuid(engine, "10000000-0000-4000-8000-000000000001")
        def verify(expected):
            rows = server.sql(f"SELECT gram_key FROM tweet_search_gram WHERE tweet_id={post} ORDER BY gram_key;", "tweet")
            actual = [int(x) for x in rows.splitlines()]
            if actual != expected:
                raise ValueError(f"{engine} index expected {expected}, found {actual}")
        def update(value):
            return f"UPDATE tweets SET content={sql_text(value)} WHERE id={post};"
        def insert(value):
            return (f"INSERT INTO tweets(id,user_id,version,content,created_at) VALUES "
                    f"({post},{who},0,{sql_text(value)},CURRENT_TIMESTAMP);")
        server.sql(insert("Ab-a"), "tweet")
        server.sql(index, "tweet")
        verify(keys["Ab-a"])
        begin = {"sqlserver": "BEGIN TRANSACTION;", "oracle": ""}.get(engine, "START TRANSACTION;")
        server.sql(begin + "\n" + update("Change 42") + "\nROLLBACK;", "tweet")
        verify(keys["Ab-a"])
        server.sql(update("Change 42"), "tweet")
        verify(keys["Change 42"])
        server.sql(update("naïve"), "tweet")
        verify([-1])
        server.sql(f"DELETE FROM tweets WHERE id={post};", "tweet")
        verify([])
        server.sql(insert("Repeat"), "tweet")
        verify(keys["Repeat"])
        return {"server": server.sql(VERSION[engine]), "image": IMAGES[engine],
                "passed": ["backfill", "rollback", "update", "unicode-candidate", "delete", "insert"]}
    finally:
        server.close()


def check(engines, dest):
    dest.mkdir(parents=True, exist_ok=False)
    dest = dest.resolve()
    report = {"jdk": JDK, "index": {}}
    try:
        keys, report["reference"], report["reference_cases"] = reference(dest)
        src = ROOT / "backend/portable-search/src/main/java/ro/tweebyte/search/WordSimilarity.java"
        probe = ROOT / "testing/phase_b/word_search/CheckScores.java"
        subprocess.run(["docker", "run", "--rm", "--mount", f"type=bind,src={src},dst=/code/WordSimilarity.java,readonly",
                        "--mount", f"type=bind,src={probe},dst=/code/CheckScores.java,readonly",
                        "--mount", f"type=bind,src={dest},dst=/proof,readonly", JDK, "sh", "-ec",
                        "javac -d /tmp /code/*.java && java -cp /tmp CheckScores /proof/scores.tsv"], check=True)
        report["scores_verified"] = True
        for engine in engines:
            report["index"][engine] = index_case(engine, keys)
    except Exception as error:
        report["error"] = str(error)
        raise
    finally:
        (dest / "receipt.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--engine", choices=ENGINES[1:], action="append", default=[])
    args = cli.parse_args()
    check(args.engine, args.out)

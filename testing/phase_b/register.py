"""Identify the bytes inside a packaged host and compare them to the resolved Maven runtime tree."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
from zipfile import ZipFile

from catalog import ENGINES, HOSTS, REACTIVE_HIBERNATE, ROOT

PINS = json.loads((ROOT / "deployment/phase-b/versions.json").read_text())
MICRONAUT_HOST = json.loads((ROOT / "deployment/phase-b/micronaut-host.json").read_text())
QUARKUS_BASELINES = tuple(pins["io.quarkus:quarkus-core"] for pins in
                         (PINS["quarkus_3_comparison"], PINS["quarkus_4_platform"]))
QUARKUS_PLATFORMS = {pins["io.quarkus:quarkus-core"]: pins for pins in
                     (PINS["quarkus_3_comparison"], PINS["quarkus_4_platform"], PINS["quarkus_4_0_2_platform"])}
SHARED = dict(PINS["shared"])
for drivers in PINS["drivers"].values():
    SHARED.update(drivers)
BOOT = {"org.springframework.boot:spring-boot", "org.springframework:spring-core"}
JPA = {"org.springframework.data:spring-data-jpa", "org.springframework.data:spring-data-commons",
       "jakarta.persistence:jakarta.persistence-api", "org.hibernate.orm:hibernate-core"}
REACTIVE = {"org.springframework.data:spring-data-commons", "org.springframework.data:spring-data-relational",
            "org.springframework.data:spring-data-r2dbc", "io.projectreactor:reactor-core", "io.r2dbc:r2dbc-spi"}
HR = {"org.hibernate.reactive:hibernate-reactive-core", "org.hibernate.orm:hibernate-core", "io.vertx:vertx-core",
      "io.vertx:vertx-sql-client", "io.smallrye.reactive:mutiny", "jakarta.persistence:jakarta.persistence-api"}
SQL_DISPATCH = ("io.vertx:vertx-sql-client", "io.vertx.sqlclient.internal.SqlClientBase$PreparedQueryImpl")
MAVEN_SCOPE = {"", "runtime", "compile"}
VERTX_CLIENTS = {
    "postgresql": ("io.vertx:vertx-pg-client", "io.vertx.pgclient.impl.PgConnectionImpl"),
    "mysql": ("io.vertx:vertx-mysql-client", "io.vertx.mysqlclient.impl.MySQLConnectionImpl"),
    "mariadb": ("io.vertx:vertx-mysql-client", "io.vertx.mysqlclient.impl.MySQLConnectionImpl"),
    "oracle": ("io.vertx:vertx-oracle-client", "io.vertx.oracleclient.impl.OracleConnectionImpl"),
    "sqlserver": ("io.vertx:vertx-mssql-client", "io.vertx.mssqlclient.impl.MSSQLConnectionImpl"),
}
DRIVER_CLASSES = {
    "postgresql": ("org.postgresql.jdbc.PgConnection", "io.r2dbc.postgresql.PostgresqlConnection"),
    "oracle": ("oracle.jdbc.driver.T4CConnection", "oracle.r2dbc.impl.OracleConnectionImpl"),
    "sqlserver": ("com.microsoft.sqlserver.jdbc.SQLServerConnection", "io.r2dbc.mssql.MssqlConnection"),
    "mysql": ("com.mysql.cj.jdbc.ConnectionImpl", "io.asyncer.r2dbc.mysql.MySqlSimpleConnection"),
    "mariadb": ("org.mariadb.jdbc.Connection", "org.mariadb.r2dbc.MariadbConnection"),
}


def gateway_libraries(host, engine):
    if host in REACTIVE_HIBERNATE:
        api = host.removeprefix("hibernate-")
        return {"provider": ("org.hibernate.reactive:hibernate-reactive-core", f"org.hibernate.reactive.{api}.impl.{api.title()}SessionImpl"),
                "sql_client": SQL_DISPATCH, "driver": VERTX_CLIENTS[engine]}
    reactive = host in ("spring-r2dbc", "jooq")
    coordinate, = (c for c in PINS["drivers"][engine] if not c.startswith("io.vertx:") and ("r2dbc" in c) == reactive)
    if host == "jooq":
        provider = ("org.jooq:jooq", "org.jooq.impl.DefaultDSLContext")
    elif reactive:
        provider = ("org.springframework.data:spring-data-r2dbc", "org.springframework.data.r2dbc.repository.support.SimpleR2dbcRepository")
    else:
        provider = ("org.hibernate.orm:hibernate-core", "org.hibernate.internal.SessionFactoryImpl")
    return {"provider": provider, "driver": (coordinate, DRIVER_CLASSES[engine][int(reactive)])}


def file_sha(path):
    with path.open("rb") as stream:
        return hash_stream(stream)


def hash_stream(stream):
    digest = sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
    return digest.hexdigest()


def required(host, engine, role):
    drivers = PINS["drivers"][engine]
    vertx, = (k for k in drivers if k.startswith("io.vertx:"))
    r2dbc, = (k for k in drivers if "r2dbc" in k)
    jdbc, = (k for k in drivers if k not in (r2dbc, vertx))
    if role == "gateway":
        return BOOT
    if host == "micronaut-native":
        if role != "user":
            raise ValueError("the native Micronaut package currently supplies the user directory")
        return {*MICRONAUT_HOST, *PINS["micronaut_native"], r2dbc}
    if host in ("spring-jpa", "entity-manager", "hibernate-session"):
        return BOOT | JPA | {jdbc}
    if host.startswith("quarkus-"):
        client = vertx.split(":vertx-")[1]
        extensions = {"io.quarkus:quarkus-core", "io.quarkus:quarkus-reactive-" + client, "io.vertx:vertx-sql-client", vertx}
    if host == "quarkus-orm":
        if engine == "oracle":
            extensions.add(jdbc)
        return HR | extensions | {"io.quarkus:quarkus-hibernate-reactive"}
    if host == "quarkus-pgpool":
        return BOOT | REACTIVE | extensions | {"io.smallrye.reactive:mutiny", "io.vertx:vertx-core"}
    if host in ("hibernate-stage", "hibernate-mutiny"):
        clients = {vertx, jdbc} if engine == "oracle" else {vertx}
        return BOOT | REACTIVE | HR | clients
    provider = {"micronaut": {"io.micronaut.data:micronaut-data-r2dbc"}, "jooq": {"org.jooq:jooq"}}.get(host, set())
    return BOOT | REACTIVE | provider | {r2dbc, "io.r2dbc:r2dbc-pool"}


def tree_nodes(tree):
    yield tree
    for child in tree.get("children", ()):
        if child.get("scope", "") in MAVEN_SCOPE:
            yield from tree_nodes(child)


def packaged(build):
    if build.is_dir():
        runner = build / "quarkus-run.jar"
        thin = (build / "app.jar").is_file() and (build / "lib").is_dir()
        if not runner.is_file() and not thin:
            raise ValueError("the bundle has neither a Quarkus runner nor app.jar with lib/")
        files = {str(f.relative_to(build)): file_sha(f) for f in sorted(build.rglob("*")) if f.is_file()}
        return {name: h for name, h in files.items() if name.endswith(".jar")}, files
    with ZipFile(build) as app:
        libs = {}
        for member in app.infolist():
            if not member.filename.startswith("BOOT-INF/lib/") or not member.filename.endswith(".jar"):
                continue
            if member.filename in libs:
                raise ValueError(f"duplicate archive entry {member.filename}")
            with app.open(member) as stream:
                libs[member.filename] = hash_stream(stream)
        if not libs:
            raise ValueError("expected an executable Spring Boot archive or Quarkus fast-jar directory")
    return libs, {build.name: file_sha(build)}


def driver_differences(by_engine):
    differences = {}
    for engine, replacements in by_engine.items():
        if engine not in PINS["drivers"] or not set(replacements) <= PINS["drivers"][engine].keys():
            raise ValueError(f"unregistered driver difference for {engine}")
        for coordinate, spec in replacements.items():
            if differences.setdefault(coordinate, spec) != spec:
                raise ValueError(f"conflicting replacement for {coordinate}")
    return differences


def verify(build, tree_file, host, engine, role, comparison_drivers=None, *, quarkus_platform=None):
    return verify_contents(*packaged(build), tree_file, host, engine, role, comparison_drivers,
                           quarkus_platform=quarkus_platform)


def verify_contents(libs, packages, tree_file, host, engine, role, comparison_drivers=None, *, quarkus_platform=None):
    resolved = defaultdict(set)
    micronaut = MICRONAUT_HOST if host == "micronaut-native" and role != "gateway" else {}
    classifiers = defaultdict(set)
    for node in tree_nodes(json.loads(tree_file.read_text())):
        coordinate = node["groupId"] + ":" + node["artifactId"]
        resolved[coordinate].add(node["version"])
        if coordinate in micronaut:
            classifiers[coordinate].add(node.get("classifier") or "")
    pins = dict(SHARED)
    if micronaut:
        pins.update(PINS["micronaut_native"])
        for coordinate, spec in micronaut.items():
            if pins.setdefault(coordinate, spec["version"]) != spec["version"]:
                raise ValueError(f"{coordinate} has inconsistent native host and shared version pins")
        if any(ga.startswith(("org.springframework:", "org.springframework.boot:", "org.springframework.data:")) for ga in resolved):
            raise ValueError("a Spring runtime is present in the native Micronaut package")
    if host.startswith("quarkus-") and role != "gateway":
        platform = quarkus_platform or PINS["quarkus_3_comparison"]["io.quarkus:quarkus-core"]
        if platform not in QUARKUS_PLATFORMS:
            raise ValueError(f"unregistered Quarkus platform {platform}")
        pins.update(QUARKUS_PLATFORMS[platform])
    elif quarkus_platform is not None:
        raise ValueError("a Quarkus platform applies only to a Quarkus data service")
    # All packaged Vert.x modules come from one platform, including transport codecs
    # and shared clients that are transitive dependencies of the selected driver.
    vertx_modules = {ga for ga in resolved if ga.startswith("io.vertx:vertx-")}
    for path in libs:
        module = re.fullmatch(r"(?:io\.vertx\.)?(vertx-[a-z0-9-]+?)-[0-9].*\.jar", Path(path).name)
        if module:
            vertx_modules.add("io.vertx:" + module[1])
    pins.update(dict.fromkeys(sorted(vertx_modules), pins["io.vertx:vertx-core"]))
    mandatory = required(host, engine, role)
    for original, patch in (comparison_drivers or {}).items():
        if not any(original in group for group in PINS["drivers"].values()) or not patch.get("reason") or not re.fullmatch(r"[0-9a-f]{64}", patch["sha256"]):
            raise ValueError("invalid frozen driver difference")
        replacement = patch["coordinate"]
        if replacement != original:
            if original in resolved:
                raise ValueError("both stock and replacement driver present")
            if replacement.split(":")[-1] == original.split(":")[-1]:
                # Boot names nested JARs by artifact and version. Check this filename once,
                # against the replacement's exact tree coordinate, version and digest.
                pins.pop(original)
        pins[replacement] = patch["version"]
        mandatory = (mandatory - {original}) | {replacement}
    reg = {}
    for ga, expected in pins.items():
        group, artifact = ga.split(":")
        # A stale second version must fail even if it is absent from the Maven tree.
        pattern = re.compile(r"^(?:" + re.escape(group) + r"\.)?" + re.escape(artifact) + r"-[0-9].*\.jar$")
        matches = {path: h for path, h in libs.items() if pattern.fullmatch(Path(path).name)}
        if not matches and ga not in mandatory and ga not in resolved:
            continue
        if resolved[ga] != {expected}:
            raise ValueError(f"{ga} expected {expected}, effective tree contained {sorted(resolved[ga])}")
        if len(matches) != 1:
            raise ValueError(f"{ga} requires one packaged library, found {list(matches)}")
        path, digest = next(iter(matches.items()))
        classifier = micronaut.get(ga, {}).get("classifier", "")
        name = f"{artifact}-{expected}" + ("-" + classifier if classifier else "") + ".jar"
        if Path(path).name not in (name, f"{group}.{name}"):
            raise ValueError(f"{ga} expected {name}, found {path}")
        if ga in micronaut:
            if classifiers[ga] != {classifier}:
                raise ValueError(f"{ga} dependency classifier differs from the native Micronaut host")
            if digest != micronaut[ga]["sha256"]:
                raise ValueError(f"{ga} JAR digest differs from the native Micronaut host")
        reg[ga] = {"version": expected, "path": path, "sha256": digest}
    if role != "gateway":
        for patch in (comparison_drivers or {}).values():
            if reg.get(patch["coordinate"], {}).get("sha256") != patch["sha256"]:
                raise ValueError("packaged driver differs from the frozen replacement")
    return {"role": role, "host": host, "engine": engine, "tree_sha256": file_sha(tree_file),
            "packages": packages, "libraries": libs, "shared": reg}


def same_bytes(left, right, coordinates):
    if not coordinates:
        raise ValueError("specify the actual provider and driver dependencies")
    for key in coordinates:
        a, b = left.get(key), right.get(key)
        if not a or a != b or not re.fullmatch(r"[a-f0-9]{64}", a):
            raise ValueError(f"byte mismatch or absent artifact at {key}")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--package", type=Path, required=True)
    cli.add_argument("--tree", type=Path, required=True)
    cli.add_argument("--host", choices=(*HOSTS, "micronaut-native"), required=True)
    cli.add_argument("--role", choices=("gateway", "user", "tweet", "interaction"), required=True)
    cli.add_argument("--engine", choices=ENGINES, required=True)
    cli.add_argument("--resume", type=Path, help="frozen register for this role/profile")
    cli.add_argument("--quarkus-platform", choices=QUARKUS_PLATFORMS)
    args = cli.parse_args()
    try:
        actual = verify(args.package, args.tree, args.host, args.engine, args.role, quarkus_platform=args.quarkus_platform)
        if args.resume and actual != json.loads(args.resume.read_text()):
            raise ValueError("packaged host or effective runtime tree changed since the freeze")
    except (ValueError, KeyError) as err:
        cli.error(str(err))
    print(json.dumps(actual, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()

"""Render a frozen whole-app Compose model for a chosen host. No containers or remote resources are created."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from catalog import BLOCKING, JOOQ_ENGINES, REACTIVE_HIBERNATE, ROLES, ROOT, has_social_target
from plan import DIALECT, native_tls

PORT = {"gateway": 8080, "user": 9091, "tweet": 9092, "interaction": 9093}
IDENTITY = ("keycloak", "keycloak-db")
IMMUTABLE = re.compile(r"[^\s]+@sha256:[0-9a-f]{64}")
TLS = "/etc/tweebyte/tls"
ROUTING_XML = ROOT / "deployment/phase-b/postgresql-read-routing.xml"
ROUTING_PATH = "/etc/tweebyte/postgresql-read-routing.xml"


def jdbc_route(url, role, reader):
    parts = urlsplit(url.removeprefix("jdbc:"))
    options = dict(parse_qsl(parts.query, keep_blank_values=True))
    options.update(sslmode="verify-full", sslrootcert=TLS + "/ca.crt",
                   targetServerType="secondary" if reader else "primary",
                   ApplicationName=f"tweebyte-{role}-{'standby' if reader else 'primary'}")
    if not reader:
        options["options"] = "-c synchronous_commit=remote_apply"
    return "jdbc:" + urlunsplit(parts._replace(query=urlencode(options)))


def read_routing(plan, role):
    eligible = plan.get("read_routing") == "eligible"
    if not eligible and plan.get("postgresql_replication_ack") != "remote_apply":
        return {}
    if (plan["engine"] != "postgresql" or plan["host"] not in BLOCKING or
            plan.get("database_topology") != "primary-standby"):
        raise ValueError("whole-app eligible read routing requires a PostgreSQL primary and standby on a blocking persistence host")
    if eligible and plan.get("postgresql_replication_ack", "remote_apply") != "remote_apply":
        raise ValueError("eligible PostgreSQL readers require remote_apply")
    if eligible and plan["isolation"]["setting"] == "SERIALIZABLE":
        raise ValueError("PostgreSQL hot standby transactions cannot use SERIALIZABLE isolation")
    capacity = plan["per_instance"]["connections"]
    if capacity < 2:
        raise ValueError("eligible read routing requires one connection for each pool per process")
    stores = plan["stores"][role]
    return {"spring.main.sources": "file:" + ROUTING_PATH,
            "spring.jpa.properties.hibernate.connection.handling_mode": "DELAYED_ACQUISITION_AND_HOLD",
            "tweebyte.routing.primary-url": jdbc_route(stores["primary"]["jdbc"], role, False),
            "tweebyte.routing.reader-url": jdbc_route(stores["standby" if eligible else "primary"]["jdbc"], role, eligible),
            "tweebyte.routing.reader-in-recovery": eligible,
            "tweebyte.routing.reader-connections": capacity // 2,
            "tweebyte.routing.writer-connections": capacity - capacity // 2}


def identity_files(role):
    return (role + "-service.p12", "truststore.p12", "ca.crt")


def database_trust(plan, role):
    if role in ROLES and (plan["host"] in REACTIVE_HIBERNATE or (plan["engine"] == "oracle" and has_social_target(plan["host"], "oracle"))):
        return native_tls(plan, plan["engine"]).get("trust_path")
    return None


def service_tls(plan, role, volumes):
    remaining = [mount for mount in volumes if mount.get("target") != TLS]
    source = "${TWEEBYTE_TLS_DIR:-./deployment/docker-compose/tls}"
    files = {f"{TLS}/{name}": f"{source}/{name}" for name in identity_files(role)}
    trust = database_trust(plan, role)
    if trust and trust not in files:
        if trust.startswith(TLS + "/"):
            fallback = source + trust[len(TLS):]
            files[trust] = "${TWEEBYTE_DB_TRUST:-" + fallback + "}"
        else:
            files[trust] = "${TWEEBYTE_DB_TRUST:?supply the host database trust material}"
    return remaining + [{"type": "bind", "source": src, "target": dest, "read_only": True,
                         "bind": {"create_host_path": False}} for dest, src in files.items()]


def runtime(plan, role):
    budget = plan["per_instance"]
    settings = {
        "tweebyte.database.engine": plan["engine"],
        "tweebyte.persistence.api": plan["host"],
        "spring.threads.virtual.enabled": plan["caller"] == "virtual",
        "app.concurrency.io.pool-size": budget["workers"],
        "app.concurrency.http-client.pool-size": budget["workers"],
        "app.concurrency.stream.pool-size": budget["workers"],
        "server.tomcat.threads.max": budget["workers"],
    }
    if "external_data" in plan:
        site = plan["external_data"]
        settings["spring.data.redis.host"] = site["data_host"]
        settings["spring.data.redis.port"] = site["redis_port"]
    if role == "gateway":
        return settings
    engine = plan["engine"]
    db = plan["stores"][role]["primary"]
    level = plan["isolation"]["setting"]
    common = {
        "spring.flyway.locations": "filesystem:/etc/tweebyte/migrations",
        "spring.flyway.url": db["jdbc"],
        "spring.flyway.default-schema": db["schema"],
    }
    if engine == "postgresql":
        common["spring.flyway.url"] += "?sslmode=verify-full&sslrootcert=/etc/tweebyte/tls/ca.crt"
    if plan["stack"] != "async":
        common["tweebyte.database.binary-uuid"] = engine in ("mysql", "oracle", "mariadb")
        common["tweebyte.database.json-media"] = role in ("tweet", "interaction") and engine != "postgresql"
    if plan["stack"] == "async":
        common.update({
            "spring.datasource.url": db["jdbc"],
            "spring.jpa.database-platform": DIALECT[engine],
            "spring.datasource.hikari.maximum-pool-size": budget["connections"],
            "spring.datasource.hikari.minimum-idle": 0,
        })
        if engine == "oracle" or (role in ("tweet", "interaction") and engine != "postgresql"):
            common["spring.jpa.mapping-resources"] = "META-INF/media-" + engine + ".xml"
        level_name = ("TRANSACTION_SQL_SERVER_SNAPSHOT_ISOLATION_LEVEL" if level == "SNAPSHOT"
                      else "TRANSACTION_" + level.replace(" ", "_"))
        common["spring.datasource.hikari.transaction-isolation"] = level_name
        key = "hibernate.default_catalog" if engine in ("mysql", "mariadb") else "hibernate.default_schema"
        common["spring.jpa.properties." + key] = db["schema"]
        if engine in ("mysql", "mariadb", "oracle"):
            common["spring.jpa.properties.hibernate.type.preferred_uuid_jdbc_type"] = "BINARY"
        if engine == "postgresql":
            common["spring.datasource.hikari.data-source-properties.sslmode"] = "verify-full"
            common["spring.datasource.hikari.data-source-properties.sslrootcert"] = TLS + "/ca.crt"
    else:
        common.update({
            "spring.r2dbc.url": db["r2dbc"],
            "app.r2dbc.pool.acquisition-scheduler.enabled": plan["host"] in ("spring-r2dbc", "jooq"),
            "app.r2dbc.disable-colocation": engine == "postgresql",
            "spring.r2dbc.pool.initial-size": 0, "spring.r2dbc.pool.min-idle": 0,
            "spring.r2dbc.pool.max-size": budget["connections"],
            "tweebyte.database.isolation": level,
        })
        if plan["host"] in ("hibernate-stage", "hibernate-mutiny"):
            tls = native_tls(plan, engine)
            if engine == "oracle":
                # The native Vert.x client receives its TLS options separately from the service URI.
                common["spring.r2dbc.url"] = db["r2dbc"].split("?", 1)[0].replace("r2dbcs:", "r2dbc:", 1)
            common["spring.profiles.include"] = plan["host"]
            common["tweebyte.database.schema"] = db["schema"]
            common["spring.r2dbc.properties.sslMode"] = tls["mode"]
            if "trust_path" in tls:
                common["spring.r2dbc.properties.sslRootCert"] = tls["trust_path"]
        elif engine in ("mysql", "mariadb"):
            cert_option = "sslCa" if engine == "mysql" else "serverSslCert"
            common["spring.r2dbc.properties." + cert_option] = "/etc/tweebyte/tls/ca.crt"
            common["spring.r2dbc.properties.sslMode"] = "VERIFY_IDENTITY" if engine == "mysql" else "verify-full"
        if plan["host"] == "jooq":
            common["spring.profiles.include"] = "jooq"
        if engine == "postgresql":
            common["spring.r2dbc.properties.schema"] = db["schema"]
            if plan["host"] not in ("hibernate-stage", "hibernate-mutiny"):
                common["spring.r2dbc.properties.sslMode"] = "VERIFY_FULL"
                common["spring.r2dbc.properties.sslRootCert"] = TLS + "/ca.crt"
    settings.update(common)
    settings.update(read_routing(plan, role))
    return settings


def router_config(instances):
    routes = ["global", "  maxconn 8192", "defaults", "  mode tcp", "  timeout connect 5s",
              "  timeout client 1h", "  timeout server 1h", "resolvers docker", "  nameserver dns 127.0.0.11:53",
              "  hold valid 1s"]
    for role, port in PORT.items():
        routes.extend((f"listen {role}", f"  bind *:{port}", "  balance roundrobin",
                       f"  server-template node 1-{instances} {role}-instances:{port} check resolvers docker init-addr none"))
    return "\n".join(routes) + "\n"


def render(base, plan, images, fixture_dir, addr, infra_addr="127.0.0.1", integration_freeze=None):
    import ipaddress
    ipaddress.ip_address(addr)
    ipaddress.ip_address(infra_addr)
    from integration_freeze import verify_integration
    verify_integration(plan, images, integration_freeze)
    if plan["host"] in ("quarkus-orm", "quarkus-pgpool"):
        raise ValueError("the standalone Quarkus Collections service is qualified independently; the whole-service Quarkus target requires a separate package and gateway qualification")
    if plan["host"] == "jooq" and plan["engine"] not in JOOQ_ENGINES:
        raise ValueError("the packaged jOOQ Open Source Edition does not include this dialect")
    if plan["engine"] != "postgresql" and plan["host"] == "micronaut":
        raise ValueError("this provider still contains PostgreSQL-specific call paths")
    bundle = json.loads((fixture_dir / "manifest.json").read_text())
    if bundle["engine"] != plan["engine"] or set(bundle["roles"]) != set(ROLES):
        raise ValueError("fixture engine or service schemas do not match")
    from fixture import stream_hash
    for role in ROLES:
        files = sorted((fixture_dir / role / "migration").glob("V*.sql"))
        expected = {p for p in bundle["sha256"] if p.startswith(role + "/migration/")}
        if not expected or {p.relative_to(fixture_dir).as_posix() for p in files} != expected:
            raise ValueError("incomplete fixture migrations for " + role)
        for path in files:
            if stream_hash(path) != bundle["sha256"][path.relative_to(fixture_dir).as_posix()]:
                raise ValueError("fixture migration digest mismatch for " + role)
    app_images = {k: v for k, v in images.items() if k != "infrastructure"}
    if set(app_images) != {*PORT, "frontend", "router"} or any(not IMMUTABLE.fullmatch(v) for v in app_images.values()):
        raise ValueError("supply immutable image references for the four roles, the frontend and the TCP router")
    result = deepcopy(base)
    services = result["services"]
    if "external_data" in plan:
        from local_replication import REMOTE, check_external, environment, validate
        validate(plan)
        if addr != plan["external_data"]["app"]:
            raise ValueError("listen on the registered app LAN address")
        for name in REMOTE:
            services.pop(name, None)
        for service in services.values():
            for name in REMOTE:
                service.get("depends_on", {}).pop(name, None)
    missing = {r + "-service" for r in PORT} | {"frontend", *IDENTITY}
    if missing - services.keys():
        raise ValueError("the base Compose model is missing required services: " + ", ".join(sorted(missing - services.keys())))
    # Authentication is part of every whole-app target, including the default Compose invocation.
    for name in IDENTITY:
        services[name].pop("profiles", None)
    services["keycloak"].setdefault("depends_on", {})["keycloak-db"] = {"condition": "service_healthy"}
    retired = {r + "-service-db" for r in ROLES}
    for key in [*retired, "toxiproxy-config", "toxiproxy"]:
        services.pop(key, None)
    infrastructure = images.get("infrastructure", {})
    if "external_data" in plan:
        infrastructure = {k: v for k, v in infrastructure.items() if k not in REMOTE}
    external = set(services) - {"frontend", *(r + "-service" for r in PORT)}
    if set(infrastructure) != external or any(not IMMUTABLE.fullmatch(v) for v in infrastructure.values()):
        raise ValueError("supply immutable infrastructure images for: " + ", ".join(sorted(external)))
    for name in external:
        services[name].pop("build", None)
        services[name]["image"] = infrastructure[name]
        for port in services[name].get("ports", []):
            port["host_ip"] = infra_addr
    for service in services.values():
        # With interpolation deferred, Compose classifies a variable containing a host path as a named volume.
        for mount in service.get("volumes", []):
            if (isinstance(mount, dict) and mount.get("type") == "volume" and not mount.get("volume")
                    and re.fullmatch(r"\$\{[A-Za-z_][A-Za-z0-9_]*:?-([.][.]?/|/)[^}]*\}", mount.get("source", ""))):
                mount["type"] = "bind"
                mount.pop("volume", None)
        dependencies = service.get("depends_on", {})
        for old in [*retired, "toxiproxy-config", "toxiproxy"]:
            dependencies.pop(old, None)
        for role in PORT:
            name = role + "-service"
            if name in dependencies:
                dependencies[role + "-instances"] = dependencies.pop(name)
    frontend = services["frontend"]
    frontend.pop("build", None)
    frontend["image"] = images["frontend"]
    frontend["ports"] = [{"host_ip": addr, "target": 80, "published": "${FRONTEND_PORT:-8081}", "protocol": "tcp"}]
    networks = set()
    for role, port in PORT.items():
        service = services.pop(role + "-service")
        services[role + "-instances"] = service
        networks.update(service.get("networks", {"default": {}}))
        for field in ("build", "ports", "container_name", "hostname", "scale", "user"):
            service.pop(field, None)
        service["image"] = images[role]
        # Match the operator-owned PKCS12 files by numeric ID on either host. No image passwd entry is required.
        service["user"] = "${TWEEBYTE_SERVICE_USER:-65532:65532}"
        service["volumes"] = service_tls(plan, role, service.get("volumes", []))
        dependencies = service.setdefault("depends_on", {})
        dependencies["application-router"] = {"condition": "service_started"}
        if role in ("gateway", "user"):
            dependencies["keycloak"] = {"condition": "service_healthy"}
        budget = plan["per_instance"]
        service.update(cpus=budget["millicpu"] / 1000, mem_limit=f"{budget['memory_mib']}m")
        deploy = service.setdefault("deploy", {})
        deploy["replicas"] = plan["instances_per_role"]
        deploy.setdefault("resources", {})["limits"] = {"cpus": str(service["cpus"]), "memory": service["mem_limit"]}
        env = service.setdefault("environment", {})
        # Compose may emit the merged environment as KEY=value entries for a service with an overlay.
        if isinstance(env, list):
            entries = (item.partition("=") for item in env)
            env = service["environment"] = {key: value if separator else None for key, separator, value in entries}
        if "external_data" in plan:
            env.update(environment(plan, role))
        settings = json.loads(env.get("SPRING_APPLICATION_JSON", "{}"))
        settings.update(runtime(plan, role))
        env["SPRING_APPLICATION_JSON"] = json.dumps(settings, separators=(",", ":"))
        # Preserve unrelated JVM settings and apply the same per-role aggregate budget to both app counts.
        raw = env.get("JAVA_TOOL_OPTIONS", "")
        default = re.fullmatch(r"\$\{(\w+):-(.*?)\}", raw)
        opts = re.sub(r"(?:^|\s)(?:-Xms\S+|-Xmx\S+|-Dreactor\.netty\.ioWorkerCount=\S+)",
                      "", default[2] if default else raw).strip()
        if default:
            opts = "${" + default[1] + ":-" + opts + "}"
        env["JAVA_TOOL_OPTIONS"] = (opts + f" -Xmx{budget['heap_mib']}m -Dreactor.netty.ioWorkerCount={budget['workers']}").strip()
        if role in ROLES:
            if settings.get("spring.main.sources") == "file:" + ROUTING_PATH:
                service.setdefault("configs", []).append({"source": "postgresql-read-routing", "target": ROUTING_PATH})
                result.setdefault("configs", {})["postgresql-read-routing"] = {"file": str(ROUTING_XML)}
            username = "${" + role.upper() + "_DB_USER:?supply the service database user}"
            password = "${" + role.upper() + "_DB_PASSWORD:?supply the service database credential}"
            env["SPRING_FLYWAY_USER"], env["SPRING_FLYWAY_PASSWORD"] = username, password
            prefix = "SPRING_DATASOURCE" if plan["stack"] == "async" else "SPRING_R2DBC"
            env[prefix + "_USERNAME"], env[prefix + "_PASSWORD"] = username, password
            service.setdefault("volumes", []).append({
                "type": "bind", "source": str((fixture_dir / role / "migration").resolve()),
                "target": "/etc/tweebyte/migrations", "read_only": True, "bind": {"create_host_path": False}})
    services["application-router"] = {
        "image": images["router"], "configs": [{"source": "application-routing", "target": "/usr/local/etc/haproxy/haproxy.cfg"}],
        "networks": {n: {"aliases": [r + "-service" for r in PORT]} for n in networks},
        "ports": [{"host_ip": addr, "target": p, "published": str(p), "protocol": "tcp"} for p in PORT.values()],
    }
    result.setdefault("configs", {})["application-routing"] = {"content": router_config(plan["instances_per_role"])}
    if "external_data" in plan:
        for service in services.values():
            service["platform"] = "linux/arm64"
        check_external(result, plan)
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "plan", "images", "fixture"):
        cli.add_argument("--" + name, type=Path, required=True)
    cli.add_argument("--listen", default="127.0.0.1")
    cli.add_argument("--infra-listen", default="127.0.0.1")
    cli.add_argument("--integration-freeze", type=Path, help="qualification freeze binding the published provider to four images")
    a = cli.parse_args()
    try:
        freeze = json.loads(a.integration_freeze.read_bytes()) if a.integration_freeze else None
        model = render(*(json.loads(path.read_text()) for path in (a.base, a.plan, a.images)), a.fixture, a.listen, a.infra_listen, freeze)
        print(json.dumps(model, indent=2))
    except (OSError, KeyError, ValueError) as err:
        cli.exit(2, f"Cannot render this target: {err}\n")

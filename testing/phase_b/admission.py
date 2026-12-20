"""Check evidence at the start or resume of a prepared run. This command never starts workloads."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from catalog import BLOCKING, REACTIVE_HIBERNATE, ROLES
from register import driver_differences, PINS, SQL_DISPATCH, VERTX_CLIENTS, file_sha, required, same_bytes, verify

CHECKSUM = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")


def adapter_trace(events, adapter, required_operations):
    """Trace ids and parent ids must follow the operation across asynchronous boundaries."""
    if not adapter or not required_operations:
        raise ValueError("missing adapter identity or application operation inventory")
    by_id = {}
    application_traces = set()
    for event in events:
        if not event.get("id") or event["id"] in by_id:
            raise ValueError("duplicate or absent trace event id")
        by_id[event["id"]] = event
        if event.get("phase") == "application":
            application_traces.add(event.get("trace"))
    seen = set()
    for driver in events:
        if driver["layer"] != "driver":
            continue
        phase = driver.get("phase")
        if phase not in ("application", "setup", "verification"):
            raise ValueError("unclassified physical driver execution")
        key = (driver["role"], driver["operation"])
        if not driver.get("trace") or not driver.get("connection") or not all(key):
            raise ValueError("driver execution has no trace, connection, operation or service")
        if phase != "application" and driver["trace"] in application_traces:
            raise ValueError("setup or verification SQL shares an application trace")
        current = driver
        visited = set()
        adapter_found = False
        while True:
            if current["id"] in visited:
                raise ValueError("cycle in adapter trace")
            visited.add(current["id"])
            if any(current.get(k) != driver.get(k) for k in ("role", "trace", "operation", "phase")):
                raise ValueError("crossed an operation, role or phase boundary")
            if current["layer"] == "adapter" and current["component"] == adapter:
                adapter_found = True
            parent = current.get("parent")
            if parent is None:
                break
            if parent not in by_id:
                raise ValueError("broken adapter trace parent")
            current = by_id[parent]
        if phase != "application":
            continue
        if not adapter_found or current["layer"] != "application":
            raise ValueError(f"driver operation bypassed {adapter}: {key}")
        seen.add(key)
    missing = set(tuple(k) for k in required_operations) - seen
    if missing or not seen:
        raise ValueError(f"no independent driver execution for {sorted(missing)}")


def file_ref(root, name):
    if not isinstance(name, str) or not name:
        raise ValueError("missing evidence path")
    path = (root / name).resolve()
    if not path.is_relative_to(root):
        raise ValueError("evidence path outside its bundle")
    return path


PROVIDERS = {
    "spring-jpa": "org.hibernate.orm:hibernate-core", "entity-manager": "org.hibernate.orm:hibernate-core",
    "hibernate-session": "org.hibernate.orm:hibernate-core", "spring-r2dbc": "org.springframework.data:spring-data-r2dbc",
    "hibernate-stage": "org.hibernate.reactive:hibernate-reactive-core", "hibernate-mutiny": "org.hibernate.reactive:hibernate-reactive-core",
    "quarkus-orm": "org.hibernate.reactive:hibernate-reactive-core", "quarkus-pgpool": "io.vertx:vertx-pg-client",
    "jooq": "org.jooq:jooq", "micronaut": "io.micronaut.data:micronaut-data-r2dbc",
}


def effective_isolation(engine, connection):
    raw = str(connection["raw_isolation"]).strip().upper().replace("-", " ").replace("_", " ")
    if connection.get("isolation_source") == "jdbc":
        raw = {"1": "READ UNCOMMITTED", "2": "READ COMMITTED", "4": "REPEATABLE READ", "8": "SERIALIZABLE", "4096": "SNAPSHOT"}.get(raw, raw)
    elif engine == "sqlserver":
        raw = {"1": "READ UNCOMMITTED", "2": "READ COMMITTED", "3": "REPEATABLE READ", "4": "SERIALIZABLE", "5": "SNAPSHOT"}.get(raw, raw)
    if engine == "postgresql" and raw == "READ UNCOMMITTED":
        return "READ COMMITTED"
    if engine == "sqlserver" and raw == "READ COMMITTED":
        rcsi = connection.get("is_read_committed_snapshot_on")
        if type(rcsi) is not bool:
            raise ValueError("missing SQL Server database row-versioning option")
        return "READ COMMITTED RCSI" if rcsi else raw
    if engine == "sqlserver" and raw == "SNAPSHOT" and connection.get("snapshot_isolation_state") != 1:
        raise ValueError("SQL Server SNAPSHOT database option is unavailable")
    return raw


def observe_profile(plan, role, runtime, register, candidate=None):
    if runtime["jdk"] != PINS["jdk"]:
        raise ValueError(f"{role} ran a different JDK build")
    if runtime["role"] != role or runtime["engine"] != plan["engine"]:
        raise ValueError(f"{role} runtime identity or engine mismatch")
    for component in (("provider", "driver") if role != "gateway" else ()):
        observed = runtime["loaded"][component]
        if not observed["class"] or observed["jar_sha256"] not in register["libraries"].values():
            raise ValueError(f"{role} missing packaged/loaded {component} match")
        coordinate = observed["coordinate"]
        if candidate:
            expected = candidate["driver_coordinates"][plan["engine"]] if component == "driver" else candidate["coordinates"]
            if expected.get(coordinate) != observed["jar_sha256"]:
                raise ValueError(f"{role} loaded different frozen {component} bytes")
        else:
            choices = ({PROVIDERS[plan["host"]]} if component == "provider" else
                       set(PINS["drivers"][plan["engine"]]) & required(plan["host"], plan["engine"], role))
            if coordinate not in choices or register["shared"].get(coordinate, {}).get("sha256") != observed["jar_sha256"]:
                raise ValueError(f"{role} loaded the wrong {component} for the engine or host")
    if role == "gateway":
        return
    host = plan["host"]
    if not candidate and (host in REACTIVE_HIBERNATE or host.startswith("quarkus-")):
        dispatch = SQL_DISPATCH if host in REACTIVE_HIBERNATE else (SQL_DISPATCH[0], "io.vertx.sqlclient.SqlClient")
        for component, (coord, cls) in (("sql_client", dispatch), ("driver", VERTX_CLIENTS[plan["engine"]])):
            observed = runtime["loaded"].get(component, {})
            packaged = register["shared"].get(coord, {})
            if (not packaged or observed.get("class") != cls or observed.get("coordinate") != coord
                    or (observed.get("version"), observed.get("jar_sha256")) != (packaged["version"], packaged["sha256"])):
                raise ValueError(f"{role} requires the loaded {coord} class and bytes for {host}")
    db = runtime["server"]
    if not all(db.get(k) for k in ("engine", "edition", "version", "schema", "primary_id", "image_digest")):
        raise ValueError(f"{role} missing database server identity")
    if not re.fullmatch("sha256:[0-9a-f]{64}", db["image_digest"]) or db["engine"] != plan["engine"]:
        raise ValueError(f"{role} invalid database image or family")
    if db["schema"] != plan["stores"][role]["primary"]["schema"]:
        raise ValueError(f"{role} connected to another schema")
    routes = {"primary"}
    if plan["read_routing"] == "eligible":
        routes.add("standby")
    expected_instances = plan["instances_per_role"]
    observations = runtime["instances"]
    if len(observations) != expected_instances or len({i["id"] for i in observations}) != expected_instances:
        raise ValueError(f"{role} distinct replica count mismatch")
    for instance in observations:
        if instance["budget"] != plan["per_instance"]:
            raise ValueError(f"{role} instance resources differ from the trial plan")
        if plan.get("postgresql_replication_ack") == "remote_apply" and plan["arm"] == "A":
            from render import ROUTING_XML
            if instance.get("routing_config_sha256") != file_sha(ROUTING_XML):
                raise ValueError(f"{role} instance has different or missing mounted routing configuration")
        if not instance["repository_entries"] or int(instance["request_count"]) < 1:
            raise ValueError(f"{role} lacks real request distribution or repository-entry evidence")
        if plan["caller"] != "reactive":
            for entry in instance["repository_entries"]:
                if type(entry["virtual"]) is not bool or entry["virtual"] != (plan["caller"] == "virtual"):
                    raise ValueError(f"{role} caller mismatch at repository entry")
        connections = instance["workload_connections"]
        if {c["route"] for c in connections} != routes:
            raise ValueError(f"{role} workload connections did not prove the requested routing")
        for c in connections:
            observed = effective_isolation(plan["engine"], c)
            if not c["session_id"] or observed != c["effective"] or observed != plan["isolation"]["expected_effective"]:
                raise ValueError(f"{role} missing requested isolation on real workload connection")
            if c["route"] == "primary" and c["server_id"] != db["primary_id"]:
                raise ValueError(f"{role} primary identity mismatch")
            if c["route"] == "standby" and (c["server_id"] == db["primary_id"] or c["read_only"] is not True):
                raise ValueError(f"{role} standby identity mismatch")
        if plan["database_topology"] == "primary-standby":
            if not db.get("standby_id") or db["standby_id"] == db["primary_id"] or not db.get("replication_position"):
                raise ValueError(f"{role} lacks physical replication evidence")
            if any(c["server_id"] != db["standby_id"] for c in connections if c["route"] == "standby"):
                raise ValueError(f"{role} reader did not use the declared standby")


def admission(root, plan, freeze, live, *, fixture_id=None):
    if "external_data" in plan:
        raise ValueError("external replication targets are preparation-only pending live host and schedule review")
    if not COMMIT.fullmatch(freeze["source_commit"]) or freeze["source_commit"] != live["source_commit"]:
        raise ValueError("unfrozen or changed Tweebyte revision")
    if set(freeze["roles"]) != {"gateway", *ROLES} or set(live["roles"]) != set(freeze["roles"]):
        raise ValueError("freeze requires all gateway and data-service roles")
    candidate = None
    if plan["arm"] in ("B", "C"):
        candidate = freeze.get("published_candidate")
        if not candidate:
            raise ValueError("published frozen candidate identity is absent")
        from integration_freeze import verify_integration
        verify_integration(plan, live["application_images"], freeze)
    differences = driver_differences(candidate.get("driver_differences", {})) if candidate else {}
    servers = {}
    for role in freeze["roles"]:
        spec = live["roles"][role]
        actual = verify(file_ref(root, spec["package"]), file_ref(root, spec["tree"]), plan["host"], plan["engine"], role,
                        differences if role != "gateway" else None,
                        quarkus_platform=plan.get("quarkus_platform") if role != "gateway" else None)
        if actual != freeze["roles"][role]:
            raise ValueError(f"{role} package, classpath or tree changed")
        profile = json.loads(file_ref(root, spec["runtime"]).read_text())
        observe_profile(plan, role, profile, actual, candidate)
        if role in ROLES:
            servers[role] = profile["server"]
    if plan["arm"] in ("B", "C"):
        # verify_integration already checked the published commit or release before package inspection.
        for role in ROLES:
            runtime = json.loads(file_ref(root, live["roles"][role]["runtime"]).read_text())
            same_bytes(candidate["coordinates"], runtime["comparison_bytes"], candidate["coordinates"])
            declared = set(candidate["driver_coordinates"][plan["engine"]])
            if not declared:
                raise ValueError("no comparison driver declared")
            same_bytes(candidate["driver_coordinates"][plan["engine"]], runtime["comparison_bytes"], declared)
        if plan["arm"] == "B":
            adapter_trace([json.loads(line) for line in file_ref(root, live["trace"]).read_text().splitlines()],
                          freeze["adapter"], freeze["required_operations"])
    evidence = live["correctness"]
    needed = {"gateway", "workload-launchers", "owner", "ordering", "rollback", "revision-race",
              "sql-reconciliation", "isolation", "background-jobs"}
    if plan["instances_per_role"] == 2:
        needed.update(("instance-distribution", "cache-visibility", "post-commit-read"))
    if plan["database_topology"] == "primary-standby":
        needed.update(("replica-lag", "standby-role", "post-commit-read"))
    synchronous = plan.get("postgresql_replication_ack") == "remote_apply"
    if not synchronous and ("postgresql-read-routing" in freeze["correctness"] or
                            (plan["engine"] == "postgresql" and plan["read_routing"] == "eligible"
                             and plan["arm"] == "A" and plan["host"] in BLOCKING)):
        raise ValueError("the PostgreSQL routing plan dropped the registered synchronous acknowledgment")
    if synchronous:
        needed.add("postgresql-read-routing")
    for key in needed:
        report = file_ref(root, evidence[key]["file"])
        if file_sha(report) != evidence[key]["sha256"] or evidence[key]["sha256"] != freeze["correctness"][key]:
            raise ValueError(f"{key} acceptance evidence absent or changed")
        if key == "postgresql-read-routing" and plan["arm"] == "A":
            check_routing_receipt(report, plan, freeze)
    result = {"source_commit": freeze["source_commit"], "freeze_sha256": sha256(json.dumps(freeze, sort_keys=True).encode()).hexdigest()}
    if synchronous:
        from pg_route_probe import probe
        result["postgresql_replication"] = probe(plan)
    if plan["engine"] in ("oracle", "sqlserver") and plan["database_topology"] == "primary-standby":
        from external_topology import check_live
        if fixture_id is not None and str(fixture_id) != live["fixture_id"]:
            raise ValueError("the topology check and prepared trial select different fixture IDs")
        clients = json.loads(file_ref(root, live["standby_clients"]).read_bytes())
        result["database_replication"] = check_live(plan, clients, live["fixture_id"], servers)
    return result


def check_routing_receipt(report, plan, freeze):
    from compare_instances import checked_isolation, checked_standby
    from journeys import checked_rows
    from render import ROUTING_XML
    receipt = json.loads(report.read_bytes())
    topology = receipt["app_topology"]
    expected = {"instances_per_role": plan["instances_per_role"], "db_topology": plan["database_topology"],
                "read_routing": plan["read_routing"], "postgresql_replication_ack": plan["postgresql_replication_ack"],
                "budget_per_role": plan["aggregate_budget_per_role"], "per_instance": plan["per_instance"]}
    if (receipt.get("error") or receipt["source_commit"] != freeze["source_commit"] or receipt["engine"] != plan["engine"]
            or receipt["host"] != plan["host"] or receipt["caller_requested"] != plan["caller"]
            or receipt["qualification_sha256"].get(ROUTING_XML.name) != file_sha(ROUTING_XML)
            or any(topology.get(k) != v for k, v in expected.items())
            or any(receipt["packages"][r] != freeze["roles"][r]["packages"]["app.jar"] for r in freeze["roles"])):
        raise ValueError("the certified PostgreSQL website differs from the frozen source, services, routing configuration or budgets")
    level = checked_isolation(receipt, plan["instances_per_role"])
    if level["requested"] != plan["isolation"]["requested"] or level["effective"] != plan["isolation"]["expected_effective"]:
        raise ValueError("the PostgreSQL routing receipt used a different workload isolation")
    if receipt["cucumber"]["features"] != ["all"] or not checked_rows([report]):
        raise ValueError("a synchronous native website requires its complete gateway suite")
    checked_standby(receipt, report.parent)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("plan", "freeze", "live"):
        cli.add_argument("--" + name, required=True, type=Path)
    args = cli.parse_args()
    try:
        print(json.dumps(admission(args.live.resolve().parent, json.loads(args.plan.read_text()),
                                   json.loads(args.freeze.read_text()), json.loads(args.live.read_text()))))
    except (KeyError, OSError, TypeError, ValueError) as err:
        cli.exit(2, f"Admission blocked: {err}\n")

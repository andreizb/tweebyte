"""Print a portable Phase B plan or CSV inventory without executing application or workload code."""
import argparse
import csv
import itertools
import json
from pathlib import Path, PurePosixPath
import re
import sys
from urllib.parse import urlencode

from blocking_trace import direct_role_entries, user_store_entries
from catalog import (COLLECTIONS, DIRECT_ORM, ENGINES, HOSTS, JOOQ_ENGINES, REACTIVE_HIBERNATE, ROLES, ROOT, SOCIAL_GATEWAY_CASES,
                     gateways, has_social_target, inventory_workloads, status)
from directory_inventory import append_directory, oracle_transport_logins
from register import PINS, QUARKUS_PLATFORMS, file_sha, gateway_libraries

STANDARD = ("READ UNCOMMITTED", "READ COMMITTED", "REPEATABLE READ", "SERIALIZABLE")
LEVELS = {engine: STANDARD for engine in ENGINES}
LEVELS["oracle"] = ("READ COMMITTED", "SERIALIZABLE")
LEVELS["sqlserver"] = (*STANDARD, "READ COMMITTED RCSI", "SNAPSHOT")
DEFAULT_PORT = dict(postgresql=5432, oracle=1521, sqlserver=1433, mysql=3306, mariadb=3306)
DIALECT = dict(postgresql="PostgreSQL", oracle="Oracle", sqlserver="SQLServer", mysql="MySQL", mariadb="MariaDB")
DIALECT = {k: "org.hibernate.dialect." + v + "Dialect" for k, v in DIALECT.items()}


def isolation(engine, requested):
    if requested not in LEVELS[engine]:
        raise ValueError(f"{engine} does not support requested isolation {requested}")
    setting = "READ COMMITTED" if requested == "READ COMMITTED RCSI" else requested
    effective = "READ COMMITTED" if engine == "postgresql" and requested == "READ UNCOMMITTED" else requested
    observation = {
        "postgresql": "SELECT pg_backend_pid(), current_setting('transaction_isolation'), pg_is_in_recovery()",
        "mysql": "SELECT CONNECTION_ID(), @@session.transaction_isolation, @@global.read_only",
        "mariadb": "SELECT CONNECTION_ID(), @@session.tx_isolation, @@global.read_only",
        "oracle": "SELECT SYS_CONTEXT('USERENV','SID'), SYS_CONTEXT('USERENV','CURRENT_SCHEMA'), SYS_CONTEXT('USERENV','DATABASE_ROLE') FROM dual",
        "sqlserver": ("SELECT @@SPID,s.transaction_isolation_level,d.is_read_committed_snapshot_on,d.snapshot_isolation_state "
                      "FROM sys.dm_exec_sessions s JOIN sys.databases d ON d.database_id=DB_ID() WHERE s.session_id=@@SPID"),
    }[engine]
    return dict(requested=requested, setting=setting, expected_effective=effective, witness_sql=observation)


def urls(engine, endpoint, tls=None):
    host, db, schema = (endpoint[k] for k in ("host", "database", "schema"))
    tcps = engine == "oracle" and tls is not None and tls["mode"] != "DISABLE"
    port = endpoint.get("port", 2484 if tcps else DEFAULT_PORT[engine])
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("invalid database port")
    if not re.fullmatch(r"[a-zA-Z0-9.-]+|\[[0-9a-fA-F:]+\]", host):
        raise ValueError("supply a hostname or bracketed IPv6 address")
    if any(not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", x) for x in (schema, db)):
        raise ValueError("invalid database or schema identifier")
    if engine in ("mysql", "mariadb") and schema != db:
        raise ValueError(f"{engine} uses the URL database as the service schema")
    address = f"{host}:{port}"
    if engine == "oracle":
        location = address + "/" + db
        jdbc, reactive = "jdbc:oracle:thin:@//" + location, "r2dbc:oracle://" + location
        if tcps:
            options = {"ssl_server_dn_match": "false" if tls["mode"] == "VERIFY_CA" else "true"}
            if "trust_path" in tls:
                options["wallet_location"] = tls["trust_path"]
            jdbc = "jdbc:oracle:thin:@tcps://" + location + "?" + urlencode(options, safe="/")
            r2dbc_options = {"oracle.net." + name: value for name, value in options.items()}
            reactive = "r2dbcs:oracle://" + location + "?" + urlencode(r2dbc_options, safe="/")
    elif engine == "sqlserver":
        jdbc, reactive = "jdbc:sqlserver://" + address + ";databaseName=" + db, "r2dbc:mssql://" + address + "/" + db
    else:
        jdbc, reactive = f"jdbc:{engine}://{address}/{db}", f"r2dbc:{engine}://{address}/{db}"
    return {"jdbc": jdbc, "r2dbc": reactive, "schema": schema}


def budgets(total, instances):
    if instances not in (1, 2):
        raise ValueError("app instances must be one or two per role")
    result = {}
    for key in ("millicpu", "memory_mib", "heap_mib", "workers", "connections"):
        v = total[key]
        if type(v) is not int or v < instances or v % instances:
            raise ValueError(f"aggregate {key} must divide equally across instances")
        result[key] = v // instances
    if result["heap_mib"] >= result["memory_mib"]:
        raise ValueError("heap must leave native memory in the container")
    return result


def topology(engine, target, physical, routing, tls=None):
    if set(target) != set(ROLES):
        raise ValueError("supply exactly the user, tweet and interaction service stores")
    if physical not in ("primary", "primary-standby") or routing not in ("primary", "eligible"):
        raise ValueError("unknown topology or read routing")
    if physical == "primary" and routing == "eligible":
        raise ValueError("eligible standby reads require a standby")
    stores = {}
    ownership = set()
    for role, endpoints in target.items():
        writer = urls(engine, endpoints["primary"], tls)
        owner = (writer["jdbc"], writer["schema"])
        if owner in ownership:
            raise ValueError("multiple data services share a database and schema")
        ownership.add(owner)
        stores[role] = {"primary": writer}
        if physical == "primary-standby":
            reader = urls(engine, endpoints["standby"], tls)
            if reader["jdbc"] == writer["jdbc"] or reader["schema"] != writer["schema"]:
                raise ValueError(f"{role} requires a distinct standby with the same service schema")
            stores[role]["standby"] = reader
    return stores


def native_tls(target, engine):
    settings = target.get("native_tls", {})
    if not isinstance(settings, dict) or set(settings) - {"mode", "trust_path"}:
        raise ValueError("native_tls accepts mode and trust_path")
    mode = settings.get("mode", "VERIFY_FULL")
    if mode not in ("VERIFY_FULL", "VERIFY_CA", "REQUIRE", "DISABLE"):
        raise ValueError("unknown native SQL TLS mode")
    if mode in ("VERIFY_CA", "VERIFY_FULL"):
        default = "/etc/tweebyte/tls/oracle-wallet" if engine == "oracle" else "/etc/tweebyte/tls/ca.crt"
        value = settings.get("trust_path", default)
        if not isinstance(value, str):
            raise ValueError("native SQL trust_path must be an absolute container path")
        trust = PurePosixPath(value)
        if not trust.is_absolute() or ".." in trust.parts:
            raise ValueError("native SQL trust_path must be an absolute container path")
        return {"mode": mode, "trust_path": str(trust)}
    if "trust_path" in settings:
        raise ValueError("select a verifying TLS mode when supplying a trust path")
    return {"mode": mode}


def configure(engine, host, caller, arm, instances, physical, routing, level, target, quarkus_platform=None):
    api, stack, executor, stock, callers = HOSTS[host]
    if caller not in callers or arm not in ("A", "B", "C") or (host == "jooq" and arm == "B"):
        raise ValueError("invalid API, caller or comparison arm")
    if host == "quarkus-pgpool" and engine != "postgresql":
        raise ValueError("PgPool requires PostgreSQL")
    if host == "jooq" and engine not in JOOQ_ENGINES:
        raise ValueError(f"the packaged jOOQ Open Source Edition does not include {engine}")
    if quarkus_platform is not None and (host != "quarkus-orm" or quarkus_platform not in QUARKUS_PLATFORMS):
        raise ValueError("select a registered platform for the Quarkus Hibernate Reactive host")
    uses_tls_settings = host in REACTIVE_HIBERNATE or (engine == "oracle" and has_social_target(host, engine))
    tls = native_tls(target, engine) if uses_tls_settings else None
    stores = topology(engine, target["stores"], physical, routing, tls)
    ack = target.get("postgresql_replication_ack")
    if engine == "postgresql" and physical == "primary-standby":
        ack = ack or ("remote_apply" if routing == "eligible" else "asynchronous")
        if ack not in ("remote_apply", "asynchronous") or routing == "eligible" and ack != "remote_apply":
            raise ValueError("eligible PostgreSQL readers require remote_apply to the dedicated standby")
    elif ack is not None:
        raise ValueError("postgresql_replication_ack requires a PostgreSQL primary and standby")
    return dict(engine=engine, api=api, host=host, stack=stack, caller=caller, executor=executor, arm=arm,
                **({"quarkus_platform": quarkus_platform or "3.40.2"} if host == "quarkus-orm" else {}),
                **({"native_tls": tls} if tls else {}),
                **({"postgresql_replication_ack": ack} if ack else {}),
                stock_provider=stock, instances_per_role=instances, database_topology=physical, read_routing=routing,
                isolation=isolation(engine, level), stores=stores, aggregate_budget_per_role=target["budget_per_role"],
                per_instance=budgets(target["budget_per_role"], instances),
                expected_gateway_features=gateways(),
                workloads=[{**w, "qualification": status(host, engine, arm, w["id"])} for w in inventory_workloads()])


def observed_caller(role, caller, layer="repository"):
    entries = role.get(layer, [])
    if not entries or role.get("driver_calls", 0) < 1:
        return False
    for entry in entries:
        if not all(entry.get(key) for key in ("owner", "method", "threadName")) or entry.get("calls", 0) < 1:
            return False
        virtual = entry.get("virtual")
        if not isinstance(virtual, bool) or (caller != "reactive" and virtual != (caller == "virtual")):
            return False
    return True


def observed_direct(trace, host, role, caller, engine, scope="social"):
    if (trace.get("api") != host or trace.get("repository") or trace.get("caller_linked_driver_calls", 0) < 1
            or not observed_caller(trace, caller, "store")):
        return False
    events = [dict(entry, layer="store") for entry in trace["store"]]
    try:
        if role == "user":
            user_store_entries(events, host)
        else:
            direct_role_entries(events, host, role, engine, scope)
    except ValueError:
        return False
    return True


def observed_provider(receipt, host, engine):
    loaded = receipt.get("loaded", {})
    for kind, (coordinate, cls) in gateway_libraries(host, engine).items():
        version = (PINS["drivers"][engine] if kind == "driver" else PINS["shared"])[coordinate]
        digests = set()
        for role in ROLES:
            component = loaded.get(role, {}).get(kind, {})
            if (component.get("coordinate"), component.get("class"), component.get("version")) != (coordinate, cls, version):
                return False
            digest = component.get("jar_sha256", "")
            if not re.fullmatch(r"[a-f0-9]{64}", digest):
                return False
            digests.add(digest)
        if len(digests) != 1:
            return False
    if host in REACTIVE_HIBERNATE:
        api = host.removeprefix("hibernate-").title()
        expected = f"ro.tweebyte.persistence.hibernate.HibernateProvider${api}Session"
    elif host == "jooq":
        expected = "ro.tweebyte.persistence.jooq.JooqStatement"
    else:
        return True
    for role in ROLES:
        entry = receipt.get("caller_observations", {}).get(role, {}).get("sql_provider", {})
        if entry.get("class") != expected or entry.get("calls", 0) < 1 or not entry.get("threads"):
            return False
    return True


def gateway_receipts(paths, *, allow_user_scope=False):
    results = {}
    for path in paths:
        receipt = json.loads(path.read_text())
        key = (receipt["host"], receipt["engine"], receipt["caller_requested"])
        host, engine, caller = key
        user_api = receipt.get("user_service_api")
        if user_api is not None:
            if host != "spring-jpa" or user_api not in ("entity-manager", "hibernate-session"):
                raise ValueError(f"{path} has an invalid user-service API {user_api}")
            if not allow_user_scope:
                raise ValueError(f"{path} qualifies {user_api} in the user service only")
        if not has_social_target(host, engine) or engine not in ENGINES or caller not in HOSTS[host][-1]:
            raise ValueError(f"{path} has an invalid native gateway profile {key}")
        if key in results:
            raise ValueError(f"supply one gateway receipt per host, engine and caller: {key}")
        packages = receipt.get("packages", {})
        observed = receipt.get("caller_observations", {})
        processes = {"gateway", *ROLES}
        complete = (user_api is None and not receipt.get("error") and set(packages) == processes
                    and all(re.fullmatch(r"[0-9a-f]{64}", digest) for digest in packages.values())
                    and all(receipt.get("jdk", {}).get(role) == PINS["jdk"] and
                            re.fullmatch(r"[0-9a-f]{64}", receipt.get("tree_sha256", {}).get(role, "")) for role in processes)
                    and receipt.get("db_version") and re.fullmatch(r".+@sha256:[0-9a-f]{64}", receipt.get("db_image", ""))
                    and observed_provider(receipt, host, engine)
                    and all(observed_direct(observed.get(role, {}), host, role, caller, engine)
                            if host in DIRECT_ORM else observed_caller(observed.get(role, {}), caller) for role in ROLES)
                    and re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", receipt.get("source_commit", "")))
        results[key] = (receipt, path.as_posix(), file_sha(path), bool(complete))
    return results


def recorded_bookmark_graph(graph):
    rows = graph.get("expected_graph", [])
    if not isinstance(rows, list) or len(rows) != 3 or any(not isinstance(row, dict) for row in rows):
        return False
    headers = [row.get("shelf", {}) for row in rows]
    if any(not isinstance(header, dict) for header in headers):
        return False
    ids = [row.get("id") for row in headers]
    cards = [row.get("cards") for row in rows]
    return (all(isinstance(key, str) and key for key in ids) and len(set(ids)) == 3
            and headers[0].get("ownerId") and all(row.get("ownerId") == headers[0]["ownerId"] for row in headers)
            and [row.get("parentId") for row in headers] == [None, ids[0], ids[1]]
            and [row.get("revision") for row in headers] == [3, 1, 0]
            and all(isinstance(group, list) for group in cards) and len(cards[0]) == 3
            and all(isinstance(card, dict) and isinstance(card.get("id"), str) and card["id"]
                    and isinstance(card.get("content"), str) for card in cards[0])
            and len({card["id"] for card in cards[0]}) == 3 and cards[1] == [cards[0][1], cards[0][0]] and not cards[2])


def collection_outcome(record, host, workload):
    evidence = record.get("collections")
    if not evidence:
        return "case absent", ""
    http = evidence.get("http", {})
    independent = evidence.get("independent", {})
    graph = evidence.get("bookmark_graph", {})
    valid = (http.get("wrong_owner") == 403 and http.get("anonymous") == 401
             and http.get("concurrent_edits") == [200, 409] and http.get("forced_rollback") == 500
             and http.get("positive_control") == 200 and independent.get("cards_after_failure") == 1
             and independent.get("revision_after_failure") == 2 and independent.get("final_cards") == 3
             and independent.get("final_revision") == 3 and graph.get("tree_depths") == [0, 1, 2]
             and graph.get("catalog_pages_checked") == 2 and graph.get("duplicate_batch_status") == 409
             and recorded_bookmark_graph(graph))
    if host in REACTIVE_HIBERNATE:
        api = host.removeprefix("hibernate-")
        trace = evidence.get("entity_trace", {})
        methods = {key for key, count in trace.get("methods", {}).items() if type(count) is int and count > 0}
        driver = record.get("loaded", {}).get("tweet", {}).get("driver", {}).get("path")
        mapped = (trace.get("session") == f"org.hibernate.reactive.{api}.impl.{api.title()}SessionImpl"
                  and driver and trace.get("driver") == Path(driver).name and trace.get("threads")
                  and {"find", "fetch", "createSelectionQuery", "createMutationQuery", "flush"} <= methods
                  and methods & {"persist", "persistAll"} and not methods & {"createNativeQuery", "createNativeMutationQuery"}
                  and trace.get("driver_calls", 0) > 0 and set(trace.get("store_operations", [])) ==
                  {"one", "page", "catalog", "tree", "create", "rename", "append"})
        path = "mapped Hibernate session" if mapped else "HTTP contract. Separate entity trace required"
    elif host == "jooq":
        trace = evidence.get("jooq_trace", {})
        driver = record.get("loaded", {}).get("tweet", {}).get("driver", {}).get("path")
        observed = (trace.get("store") == "ro.tweebyte.tweetservice.collections.DirectJooqShelfDatabase"
                    and driver and trace.get("driver") == Path(driver).name and trace.get("driver_calls", 0) > 0
                    and all(trace.get("store_calls", {}).get(k, 0) > 0 for k in ("rows", "update", "transaction"))
                    and all(trace.get("dsl_calls", {}).get(k, 0) > 0 for k in ("resultQuery", "query", "transactionPublisher")))
        path = "direct jOOQ SQL" if observed else "HTTP contract. Separate jOOQ trace required"
    elif host in DIRECT_ORM:
        trace = evidence.get("orm_trace", {})
        valid = valid and observed_direct(trace, host, "tweet", record["caller_requested"], record["engine"], "shelves")
        path = HOSTS[host][0] if valid else "direct ORM Collections trace required"
    elif host == "spring-jpa":
        path = "Jakarta EntityManager in the Spring service"
    else:
        path = "Spring Data R2DBC repository" if workload in ("collections-page", "collections-lookup") else "Spring DatabaseClient"
    return ("passed" if valid else "incomplete Collections evidence"), path


def inventory(writer, receipts=(), directory_receipts=(), directory_package=None, *, recorded_only=False):
    import ai_routes

    evidence = gateway_receipts(receipts)
    runtime_fields = ("db_version", "db_image", "jdk", "tree_sha256", "loaded")
    writer.writerow(("engine", "framework_api", "caller", "executor", "arm", "provider", "feature", "workload",
                     "relational_roles", "sql_access", "purpose", "launcher", "qualification",
                     "gateway_case", "gateway_case_status", "gateway_source_commit", "gateway_packages_sha256",
                     "gateway_receipt", "gateway_receipt_sha256", "gateway_access_path", "launcher_parameters",
                     *("gateway_" + field for field in runtime_fields), "gateway_observed_oracle_logins"))
    for engine, (host, (api, _, executor, stock, callers)) in itertools.product(ENGINES, HOSTS.items()):
        for caller, arm, w in itertools.product(callers, ("A", "C") if host == "jooq" else ("A", "B", "C"), inventory_workloads()):
            if w["access"] == "none" and arm != "A":
                continue
            provider = {"A": stock, "B": "frozen adapter", "C": "frozen direct"}[arm]
            native_gateway = arm == "A" and has_social_target(host, engine)
            case = SOCIAL_GATEWAY_CASES.get(w["id"], "") if native_gateway else ""
            is_collection = (native_gateway and w["id"].startswith("collections-")
                             and w["id"].removeprefix("collections-") in COLLECTIONS)
            is_ai = native_gateway and w["id"].startswith("ai-")
            if is_collection or is_ai:
                case = w["id"]
            linked_receipt = evidence.get((host, engine, caller)) if case else None
            if recorded_only and linked_receipt is None:
                continue
            gateway = [case, "receipt required" if case else "", "", "", "", "", ""]
            runtime = [""] * (len(runtime_fields) + 1)
            if linked_receipt is not None:
                record, path, digest, complete = linked_receipt
                runtime = [json.dumps(record[field], sort_keys=True) if isinstance(record.get(field), dict)
                           else record.get(field, "") for field in runtime_fields]
                count = record.get("app_topology", {}).get("instances_per_role")
                processes = {f"{role}-{i + 1}" for role in ROLES for i in range(count)} if count else set(ROLES)
                runtime.append(oracle_transport_logins(record, processes))
                if is_collection:
                    outcome, access = collection_outcome(record, host, w["id"])
                elif is_ai:
                    outcome, access = ai_routes.evidence(record, path, case.removeprefix("ai-"))
                else:
                    outcome = record["journeys"].get(case, {}).get("status", "case absent")
                    access = "forwarded native SQL" if host in REACTIVE_HIBERNATE else HOSTS[host][0]
                    if host == "jooq":
                        access = "service SQL forwarded to jOOQ"
                if outcome == "passed" and not complete:
                    outcome = "passed with incomplete receipt"
                gateway = [case, outcome, record.get("source_commit", ""), json.dumps(record.get("packages", {}), sort_keys=True),
                           path, digest, access]
            writer.writerow((engine, api, caller, executor, arm, provider, w["feature"], w["id"], w["owners"],
                             w["access"], w["behavior"], w["launcher"], status(host, engine, arm, w["id"]), *gateway,
                             json.dumps(w["parameters"], sort_keys=True), *runtime))
    append_directory(writer, directory_receipts, directory_package, recorded_only=recorded_only)


def example_target(engine):
    target = json.loads((ROOT / "deployment/phase-b/target.example.json").read_text())
    for role, endpoints in target["stores"].items():
        for endpoint in endpoints.values():
            if engine in ("mysql", "mariadb"):
                endpoint["schema"] = endpoint["database"]
            elif engine == "oracle":
                endpoint.update(database="FREEPDB1", schema="TB_" + role.upper())
            elif engine == "sqlserver":
                endpoint["schema"] = "dbo"
    return target


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="action", required=True)
    sample = commands.add_parser("example-target", help="print the site configuration template for one relational engine")
    sample.add_argument("--engine", choices=ENGINES, required=True)
    inv = commands.add_parser("inventory")
    inv.add_argument("--gateway-receipt", type=Path, action="extend", nargs="+", default=[],
                     help="join selected native gateway receipts to the corresponding workload, engine and caller")
    inv.add_argument("--directory-receipt", type=Path, action="extend", nargs="+", default=[],
                     help="join four native Micronaut user routes per engine")
    inv.add_argument("--directory-package", type=Path, help="frozen Micronaut directory bundle used for those receipts")
    inv.add_argument("--recorded-only", action="store_true",
                     help="export only rows linked to supplied receipts, preserving missing cases and failed outcomes")
    p = commands.add_parser("configure")
    p.add_argument("--target", type=Path, required=True)
    p.add_argument("--engine", choices=ENGINES, required=True)
    p.add_argument("--host", choices=HOSTS, required=True)
    p.add_argument("--caller", choices=("platform", "virtual", "reactive"), required=True)
    p.add_argument("--arm", choices=("A", "B", "C"), default="A")
    p.add_argument("--instances", type=int, choices=(1, 2), default=1)
    p.add_argument("--db-topology", choices=("primary", "primary-standby"), default="primary")
    p.add_argument("--routing", choices=("primary", "eligible"), default="primary")
    p.add_argument("--isolation", default="READ COMMITTED")
    p.add_argument("--quarkus-platform", choices=QUARKUS_PLATFORMS)
    args = cli.parse_args()
    if args.action == "example-target":
        print(json.dumps(example_target(args.engine), indent=2))
        return
    if args.action == "inventory":
        try:
            inventory(csv.writer(sys.stdout), args.gateway_receipt, args.directory_receipt, args.directory_package,
                      recorded_only=args.recorded_only)
        except (OSError, ValueError, KeyError) as err:
            cli.error(str(err))
        return
    try:
        target = json.loads(args.target.read_text())
        plan = configure(args.engine, args.host, args.caller, args.arm, args.instances, args.db_topology,
                         args.routing, args.isolation, target, args.quarkus_platform)
    except (ValueError, KeyError) as err:
        cli.error(str(err))
    print(json.dumps(plan, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

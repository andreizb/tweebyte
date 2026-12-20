"""List gateway scenarios from source or export the observed scenarios from packaged gateway runs."""
import argparse
import csv
import io
import json
from pathlib import Path
import re
import subprocess
import sys
from xml.etree import ElementTree

import ai_routes
from catalog import BLOCKING, DIRECT_ORM, ENGINES, HOSTS, REACTIVE_HIBERNATE, ROLES, ROOT, SOCIAL_GATEWAY_CASES, gateways, has_social_target
from check_users import JDK
from cucumber import source_tree
from cucumber_source import selection, source_cases
from image_bundle import verify_media_journey
from plan import collection_outcome, gateway_receipts
from register import file_sha

SCENARIO = re.compile(r"^\s*Scenario(?: Outline)?:\s*(.+?)\s*$")
MODULE = ROOT / "testing/functional-equivalence"
LAYOUT_COLUMNS = ("instances_per_role", "database_topology", "read_routing", "requested_isolation", "observed_isolation")


def write(writer):
    writer.writerow(("feature_area", "feature", "scenario", "gherkin_file", "line", "cucumber_selector"))
    for name in gateways():
        path = Path(name)
        for line, text in enumerate((ROOT / path).read_text().splitlines(), 1):
            match = SCENARIO.match(text)
            if match:
                location = (ROOT / path).relative_to(MODULE / "src/test/resources")
                writer.writerow((path.parent.name, path.stem, match[1], name, line,
                                 "classpath:" + str(location) + ":" + str(line)))


def dimensions(record):
    topology = record.get("app_topology", {})
    size = topology.get("instances_per_role")
    isolation = record.get("isolation", {})
    witnesses = isolation.get("workload_connections", {})
    names = {f"{role}-{i}" for role in ROLES for i in range(1, size + 1)} if size else set(ROLES)
    levels = {row["effective"] for row in witnesses.values() if row.get("observations", 0) > 0}
    complete = set(witnesses) == names and all(row.get("observations", 0) > 0 for row in witnesses.values())
    effective = next(iter(levels)) if complete and len(levels) == 1 else None
    return size, topology.get("db_topology"), topology.get("read_routing"), isolation.get("requested"), effective


def observed(writer, paths):
    if len({path.resolve() for path in paths}) != len(paths):
        raise ValueError("supply each gateway receipt once")
    writer.writerow(("engine", "framework_api", "caller", "provider", "feature", "scenario", "cucumber_selector",
                     "scenario_status", "suite_status", "application_commit", "packages_sha256", "harness_commit",
                     "report_sha256", "gateway_receipt_complete", "gateway_receipt", "gateway_receipt_sha256",
                     "http_entry_point", *LAYOUT_COLUMNS, "postgresql_replication_ack"))
    for path in paths:
        entries = gateway_receipts([path], allow_user_scope=True)
        (host, engine, caller), = entries
        record, _, receipt_sha, complete = entries[host, engine, caller]
        layout = dimensions(record)
        api = HOSTS[host][0]
        if "user_service_api" in record:
            api = f"user {HOSTS[record['user_service_api']][0]}, tweet and interaction {api}"
        suite = record["cucumber"]
        report = path.parent / "cucumber/cucumber-report.json"
        if file_sha(report) != suite["report_sha256"]:
            raise ValueError(f"{path}: Cucumber report digest differs from the gateway receipt")
        summary = ElementTree.parse(report.parent / "failsafe-reports/failsafe-summary.xml").getroot()
        for key in ("completed", "failures", "errors", "skipped"):
            if int(summary.findtext(key)) != suite[key]:
                raise ValueError(f"{path}: Failsafe {key} differs from the gateway receipt")
        cases = {}
        for group in json.loads(report.read_bytes()):
            uri = group["uri"]
            if not uri.startswith("classpath:features/"):
                raise ValueError(f"{path}: unexpected Cucumber feature URI {uri}")
            for case in group.get("elements", []):
                if case["type"] != "scenario":
                    continue
                selector = f"{uri}:{case['line']}"
                if selector in cases:
                    raise ValueError(f"{path}: duplicate scenario {selector}")
                statuses = {step.get("result", {}).get("status", "unknown")
                            for phase in ("before", "steps", "after") for step in case.get(phase, [])}
                if not case.get("steps"):
                    statuses.add("unknown")
                unsettled = sorted(statuses - {"passed", "skipped"})
                status = ", ".join(unsettled) if unsettled else ("skipped" if "skipped" in statuses else "passed")
                cases[selector] = (uri.removeprefix("classpath:features/"), case["name"], status)
        if len(cases) != suite["completed"]:
            raise ValueError(f"{path}: Failsafe and the scenario report disagree on the number of cases")
        suite_passed = (bool(cases) and suite.get("passed") is True and suite["exit_code"] == 0
                        and not any(suite[k] for k in ("failures", "errors", "skipped"))
                        and all(status == "passed" for _, _, status in cases.values()))
        for selector, (feature, name, status) in cases.items():
            writer.writerow((engine, api, caller, HOSTS[host][3], feature, name, selector, status,
                             "passed" if suite_passed else "incomplete or failed", record["source_commit"],
                             json.dumps(record["packages"], sort_keys=True), suite["harness_commit"],
                             suite["report_sha256"], complete, str(path), receipt_sha, suite.get("gateway_base_url"), *layout,
                             record.get("app_topology", {}).get("postgresql_replication_ack")))


def checked_rows(paths):
    output = io.StringIO()
    observed(csv.writer(output), paths)
    output.seek(0)
    rows = list(csv.DictReader(output))
    if not rows or any(row["scenario_status"] != "passed" or row["suite_status"] != "passed"
                       or row["gateway_receipt_complete"] != "True" for row in rows):
        raise ValueError("every selected run must have passed with complete gateway evidence")
    return rows


def checked_tree(suite):
    revision = suite["harness_commit"]
    if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", revision):
        raise ValueError("missing Cucumber source revision")
    tree = source_tree(revision)
    if suite.get("harness_tree", tree) != tree:
        raise ValueError("recorded Cucumber tree differs from the selected Git revision")
    return tree


def partitioned(writer, paths, reference, *, report_gaps=False):
    """Verify disjoint runs against a complete gateway suite before exporting any of their rows."""
    baseline = json.loads(reference.read_text())
    if baseline["cucumber"]["features"] != ["all"]:
        raise ValueError("the reference must include the complete Cucumber suite")
    expected = checked_rows([reference])
    combined = checked_rows(paths)
    common = ("host", "caller_requested", "source_commit", "packages", "jdk", "fixture_id")
    same_target = ("engine", "db_image", "db_version", "jdk_image", "fixture_manifest_sha256",
                   "observer_sha256", "qualification_sha256", "loaded", "tree_sha256", "database_memory_mib")
    target = json.loads(paths[0].read_text())
    reference_tree = checked_tree(baseline["cucumber"])
    covered = {}
    for path in paths:
        record = json.loads(path.read_text())
        mismatches = [key for key in common if record[key] != baseline[key]]
        mismatches += [key for key in same_target if record[key] != target[key]]
        if (dimensions(record) != dimensions(target) or record.get("app_topology", {}).get("postgresql_replication_ack")
                != target.get("app_topology", {}).get("postgresql_replication_ack") or record.get("app_topology", {}).get("budget_per_role")
                != target.get("app_topology", {}).get("budget_per_role")):
            mismatches.append("application count, database topology, routing, isolation or resource budget")
        if any(record.get(k) != target.get(k) for k in ("runtime_image_register_sha256", "user_service_api")):
            mismatches.append("runtime images or user-service API")
        if record.get("frontend", {}).get("register_sha256") != target.get("frontend", {}).get("register_sha256"):
            mismatches.append("website images")
        if record["cucumber"]["harness_commit"] != target["cucumber"]["harness_commit"]:
            mismatches.append("Cucumber harness commit")
        if checked_tree(record["cucumber"]) != reference_tree:
            mismatches.append("Cucumber harness tree")
        if mismatches:
            raise ValueError(f"{path}: partition settings differ in {', '.join(mismatches)}")
        hashes = record["cucumber"]["feature_sha256"]
        if overlap := covered.keys() & hashes.keys():
            raise ValueError(f"repeated features across partitions: {', '.join(sorted(overlap))}")
        covered.update(hashes)
    reference_hashes = baseline["cucumber"]["feature_sha256"]
    different_hash = any(reference_hashes.get(name) != sha for name, sha in covered.items())
    if different_hash or (not report_gaps and covered != reference_hashes):
        raise ValueError("the selected feature files and hashes differ from the full reference suite")
    def cases(rows):
        return {(row["cucumber_selector"], row["scenario"]) for row in rows}
    selected = [r for r in expected if r["feature"] in covered] if report_gaps else expected
    if len(combined) != len(selected) or cases(combined) != cases(selected):
        raise ValueError("scenario selectors or names differ from the complete reference suite")
    if report_gaps:
        done = {r["cucumber_selector"]: r for r in combined}
        writer.writerow(("engine", "host", "caller", "source_commit", "feature", "scenario", "cucumber_selector",
                         "case_status", "target_receipt", "target_receipt_sha256", "reference_receipt_sha256"))
        for r in expected:
            row = done.get(r["cucumber_selector"], {})
            writer.writerow((target["engine"], target["host"], target["caller_requested"], target["source_commit"],
                             r["feature"], r["scenario"], r["cucumber_selector"], "passed" if row else "unverified",
                             row.get("gateway_receipt", ""), row.get("gateway_receipt_sha256", ""), r["gateway_receipt_sha256"]))
        return
    writer.writerow(combined[0].keys())
    writer.writerows(row.values() for row in combined)


def checked_website(r, path, complete):
    cases = set(SOCIAL_GATEWAY_CASES.values()) | {"hashtag-search", "interaction-counts", "tweet-media-write"}
    if (not complete or not cases <= r["journeys"].keys() or any(v["status"] != "passed" for v in r["journeys"].values())
            or collection_outcome(r, r["host"], "collections-tree")[0] != "passed"):
        raise ValueError(f"{path}: incomplete website journeys or bookmark evidence")
    verify_media_journey(r["journeys"]["tweet-media-write"])
    site, browser = r["frontend"], r["browser"]
    if not all(re.fullmatch(r"[a-f0-9]{64}", digest or "") for digest in
               (r.get("runtime_image_register_sha256"), site.get("register_sha256"), r.get("observer_sha256"))):
        raise ValueError(f"{path}: missing backend, frontend or observer digest")
    if (not site["swagger_ui"] or site["unauthenticated_shelves_status"] != 401
            or (browser["reloaded"], browser["committed_accounts"], browser["committed_tagged_tweets"]) != (True, 1, 1)):
        raise ValueError(f"{path}: the site or browser commit checks failed")
    if browser.get("result_sha256"):
        raw = path.with_name("browser-result.json")
        if file_sha(raw) != browser["result_sha256"] or any(browser[k] != v for k, v in json.loads(raw.read_bytes()).items()):
            raise ValueError(f"{path}: original Chromium result differs from the receipt")
    return checked_tree(r["cucumber"]), checked_rows([path])


def recording_events(path):
    output = subprocess.check_output(["docker", "run", "--rm", "--network", "none", "--read-only",
        "--mount", f"type=bind,src={path.resolve()},dst=/input.jfr,readonly", "--entrypoint", "jfr",
        JDK, "print", "--json", "--stack-depth", "1", "--events", "ro.tweebyte.PhaseBCall", "/input.jfr"])
    return [event["values"] for event in json.loads(output)["recording"]["events"]]


def caller_recordings(record, path):
    from check_gateway_social import repository_entries

    host, caller = record["host"], record["caller_requested"]
    topology = record.get("app_topology", {})
    size = topology.get("instances_per_role")
    result = {}
    for role in ROLES:
        expected = record["caller_observations"][role]
        driver = Path(record["loaded"][role]["driver"]["path"]).name
        names = [f"{role}-{i + 1}" for i in range(size)] if size else [role]
        events, digests = [], {}
        for name in names:
            trace = path.parent / name / "entries.jfr"
            digest = file_sha(trace)
            source = topology["processes"][name] if size else expected
            if digest != source.get("jfr_sha256"):
                raise ValueError(f"{trace}: caller recording differs from the original process")
            digests[name] = digest
            events.extend(recording_events(trace))
        observed = repository_entries(events, caller, driver, host, role=role, engine=record["engine"])
        if any(value != expected.get(key) for key, value in observed.items()):
            raise ValueError(f"{path}: {role} recorded repository or JDBC calls differ from the receipt")
        layer = "store" if host in DIRECT_ORM else "repository"
        entries = observed[layer]
        result[role] = {"entry": layer, "entry_calls": sum(e["calls"] for e in entries),
                        "virtual_calls": sum(e["calls"] for e in entries if e["virtual"]),
                        "physical_driver_calls": observed["driver_calls"], "recordings": digests}
    return result


def common_feature_rows(suite, registered, batch, feature):
    scope = selection(suite, *registered, batch)
    rows = [{**row, "original_suite_scope": scope, "original_suite_scenarios": suite["completed"]}
            for row in batch if row["feature"] == feature]
    if not rows:
        raise ValueError(f"the requested feature is missing or has no executable scenarios: {feature}")
    return rows


def matched_websites(writer, paths, *, hibernate_pair=False, caller_pair=False, common_feature=None):
    """Compare website suites with one varying dimension, the engine, native API or blocking caller."""
    records = gateway_receipts(paths)
    if not records:
        raise ValueError("supply the native website receipts to compare")
    host, engine, caller = next(iter(records))
    if hibernate_pair:
        if records.keys() != {(api, engine, "reactive") for api in REACTIVE_HIBERNATE}:
            raise ValueError("supply both Hibernate Reactive Stage and Mutiny website receipts on the same engine")
    elif caller_pair:
        if host not in BLOCKING or records.keys() != {(host, engine, thread) for thread in ("platform", "virtual")}:
            raise ValueError("supply platform and virtual callers for the same blocking API and database")
    elif records.keys() != {(host, db, caller) for db in ENGINES if has_social_target(host, db)}:
        raise ValueError("supply one website receipt for the same host and caller on every supported engine")
    revision = next(iter(records.values()))[0]["cucumber"]["harness_commit"] if common_feature else None
    registered = source_cases(revision) if common_feature else None
    shared = None
    sources = {}
    rows = []
    for (host, _, _), (r, filename, _, complete) in records.items():
        path = Path(filename)
        tree, batch = checked_website(r, path, complete)
        site, browser, suite = r["frontend"], r["browser"], r["cucumber"]
        features = suite["feature_sha256"]
        if common_feature:
            if suite["harness_commit"] != revision:
                raise ValueError(f"{path}: the Cucumber suite revision differs")
            batch = common_feature_rows(suite, registered, batch, common_feature)
            features = {common_feature: features[common_feature]}
        settings = {k: r[k] for k in ("source_commit", "packages", "tree_sha256", "jdk", "jdk_image", "fixture_id",
                                        "observer_sha256", "runtime_image_register_sha256")}
        settings.update(frontend=site["register_sha256"], router=site["router_image"], browser=browser["driver_image"],
                        layout=dimensions(r)[:4], replication_ack=r.get("app_topology", {}).get("postgresql_replication_ack"),
                        harness=tree, features=features,
                        scenarios={(row["cucumber_selector"], row["scenario"]) for row in batch},
                        provider=r["loaded"]["tweet"]["provider"]["jar_sha256"])
        if hibernate_pair or caller_pair:
            settings.update({key: r[key] for key in ("db_image", "db_version", "fixture_manifest_sha256",
                                                      "database_memory_mib", "qualification_sha256")})
            settings["role_budgets"] = r.get("app_topology", {}).get("budget_per_role")
            settings["loaded_dependencies"] = {role: {kind: (lib["coordinate"], lib["version"], lib["jar_sha256"])
                                                        for kind, lib in r["loaded"][role].items()} for role in ROLES}
        if shared is None:
            shared = settings
        differences = [k for k in shared if shared[k] != settings[k]]
        if differences:
            raise ValueError(f"{path}: website inputs differ in {', '.join(differences)}")
        # Engine-specific helpers may only occur on their own engine. Every common helper must agree.
        helpers = r["qualification_sha256"]
        if not {"check_gateway_social.py", "cucumber.py", "fixture.py"} <= helpers.keys():
            raise ValueError(f"{path}: incomplete qualification source register")
        for name, digest in helpers.items():
            if sources.setdefault(name, digest) != digest:
                raise ValueError(f"{path}: qualification source {name} differs between websites")
        driver = r["loaded"]["tweet"]["driver"]
        callers = json.dumps(caller_recordings(r, path), sort_keys=True) if caller_pair else None
        for row in batch:
            row.update(harness_tree=tree, backend_oci_register_sha256=settings["runtime_image_register_sha256"],
                       frontend_oci_register_sha256=settings["frontend"], fixture_id=r["fixture_id"],
                       loaded_driver=driver["coordinate"], driver_version=driver["version"], driver_sha256=driver["jar_sha256"],
                       db_version=r["db_version"], db_image=r["db_image"])
            if hibernate_pair:
                libraries = r["loaded"]["tweet"]
                row.update(loaded_provider_class=libraries["provider"]["class"], provider_sha256=settings["provider"],
                           sql_client_version=libraries["sql_client"]["version"], sql_client_sha256=libraries["sql_client"]["jar_sha256"])
            if caller_pair:
                row.update(loaded_provider_class=r["loaded"]["tweet"]["provider"]["class"],
                           provider_sha256=settings["provider"], repository_and_driver_calls=callers)
        rows.extend(batch)
    writer.writerow(rows[0].keys())
    writer.writerows(row.values() for row in rows)


def ai_paths(writer, paths):
    results = []
    for (host, engine, caller), (record, filename, digest, complete) in gateway_receipts(paths).items():
        if not complete or not record.get("ai_database"):
            raise ValueError(f"{filename}: a complete gateway run with AI database recordings is required")
        for case in ai_routes.ROUTES:
            _, access = ai_routes.evidence(record, filename, case, replay=True)
            detail = record["ai_database"]["cases"][case]
            events = {name: p["driver_events"] for name, p in detail["processes"].items()}
            recordings = {name: p["jfr_sha256"] for name, p in detail["processes"].items()}
            results.append((engine, host, caller, case, access, detail["route"], detail["body_sha256"],
                            json.dumps(events, sort_keys=True), json.dumps(recordings, sort_keys=True),
                            record["source_commit"], json.dumps(record["packages"], sort_keys=True), filename, digest))
    writer.writerow(("engine", "framework_api", "caller", "ai_case", "database_access", "route", "response_sha256",
                     "driver_events", "jfr_sha256", "application_commit", "packages_sha256", "gateway_receipt", "gateway_receipt_sha256"))
    writer.writerows(results)


def fetch_plans(writer, paths):
    from check_gateway_social import check_fetch_trace
    from plan import collection_outcome

    results = []
    baseline = None
    for (host, engine, caller), (record, filename, receipt_sha, complete) in gateway_receipts(paths).items():
        if host not in REACTIVE_HIBERNATE or not complete or collection_outcome(record, host, "collections-tree") != ("passed", "mapped Hibernate session"):
            raise ValueError(f"{filename}: a complete mapped Hibernate gateway receipt is required")
        inputs = {key: record[key] for key in ("source_commit", "packages", "jdk", "fixture_id", "observer_sha256", "qualification_sha256")}
        if baseline is not None and inputs != baseline:
            raise ValueError(f"{filename}: application, fixture, JDK or qualification code differs")
        baseline = inputs
        shelves = record["collections"]
        graph = shelves["bookmark_graph"]["expected_graph"]
        root = graph[0]["shelf"]
        root_path = "/shelves/" + root["id"]
        cases = {
            "header": ("one", root_path, 0, 0),
            "joined-catalog": ("catalog", "/owners/" + root["ownerId"] + "/catalog?limit=1&offset=0", 0, 2),
            "lazy-root": ("tree", root_path + "/tree?depth=0&width=1", 1 + len(graph[0]["cards"]), 0),
            "lazy-tree": ("tree", root_path + "/tree?depth=2&width=1", sum(1 + len(row["cards"]) for row in graph), 2),
        }
        plans = shelves["fetch_plans"]
        if cases.keys() != plans.keys():
            raise ValueError(f"{filename}: exactly four individual shelf request recordings are required")
        count = record.get("app_topology", {}).get("instances_per_role")
        names = {f"tweet-{i}" for i in range(1, count + 1)} if count else {"tweet"}
        driver = Path(record["loaded"]["tweet"]["driver"]["path"]).name
        for case, (method, route, fetches, selections) in cases.items():
            entry = plans[case]
            digests = entry["jfr_sha256"]
            if entry["path"] != route or digests.keys() != names:
                raise ValueError(f"{filename}: {case} route or tweet instances differ")
            events = []
            for name, digest in sorted(digests.items()):
                trace = Path(filename).parent / name / (case + ".jfr")
                if file_sha(trace) != digest:
                    raise ValueError(f"{trace}: recording digest differs")
                events.extend(recording_events(trace))
            observed = check_fetch_trace(events, host, driver, method, fetches, selections)
            if any(observed[key] != entry[key] for key in observed):
                raise ValueError(f"{filename}: {case} recorded calls differ from its gateway receipt")
            results.append((engine, host, caller, case, route, observed["methods"].get("fetch", 0),
                            observed["methods"].get("createSelectionQuery", 0), observed["driver_calls"], observed["session"],
                            driver, record["db_version"], record["db_image"], record["source_commit"], record["packages"]["tweet"],
                            record["observer_sha256"], json.dumps(digests, sort_keys=True), filename, receipt_sha))
    writer.writerow(("engine", "framework_api", "caller", "case", "route", "explicit_fetch_calls", "selection_queries",
                     "physical_driver_events", "session", "driver", "db_version", "db_image", "application_commit",
                     "tweet_jar_sha256", "observer_sha256", "jfr_sha256", "gateway_receipt", "gateway_receipt_sha256"))
    writer.writerows(results)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--gateway-receipt", type=Path, action="extend", nargs="+", default=[],
                     help="export observed outcomes from a gateway receipt and its adjacent Cucumber reports")
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--match-full-suite", type=Path, metavar="REFERENCE",
                     help="verify that successful disjoint runs cover every case in a full reference gateway receipt")
    mode.add_argument("--partition-coverage", type=Path, metavar="REFERENCE",
                      help="list passed and unverified scenarios using only successful, matching disjoint groups")
    mode.add_argument("--fetch-plans", action="store_true", help="replay the four shelf request recordings per gateway profile")
    mode.add_argument("--ai-paths", action="store_true", help="replay each streaming or buffered AI request's three data-service recordings")
    mode.add_argument("--match-engines", action="store_true",
                      help="require the same native website build, browser journey and functional cases on every supported engine")
    cli.add_argument("--common-feature", metavar="PATH",
                     help="with --match-engines, compare one complete source feature and retain each original suite's scope")
    mode.add_argument("--match-hibernate-apis", action="store_true",
                      help="compare Stage and Mutiny on one engine with the same website, driver bytes and functional cases")
    mode.add_argument("--match-callers", action="store_true",
                      help="compare a blocking API on platform and virtual threads and replay every data role's original caller recording")
    args = cli.parse_args()
    try:
        if args.common_feature and not args.match_engines:
            cli.error("--common-feature requires --match-engines")
        if args.match_full_suite or args.partition_coverage:
            if not args.gateway_receipt:
                cli.error("supply the partition gateway receipts")
            partitioned(csv.writer(sys.stdout), args.gateway_receipt, args.match_full_suite or args.partition_coverage,
                        report_gaps=args.partition_coverage is not None)
        elif args.match_engines or args.match_hibernate_apis or args.match_callers:
            matched_websites(csv.writer(sys.stdout), args.gateway_receipt, hibernate_pair=args.match_hibernate_apis,
                             caller_pair=args.match_callers, common_feature=args.common_feature)
        elif args.ai_paths:
            if not args.gateway_receipt:
                cli.error("--ai-paths needs its gateway receipts")
            ai_paths(csv.writer(sys.stdout), args.gateway_receipt)
        elif args.fetch_plans:
            if not args.gateway_receipt:
                cli.error("--fetch-plans also needs its gateway receipts")
            fetch_plans(csv.writer(sys.stdout), args.gateway_receipt)
        elif args.gateway_receipt:
            observed(csv.writer(sys.stdout), args.gateway_receipt)
        else:
            write(csv.writer(sys.stdout))
    except (OSError, KeyError, TypeError, ValueError, ElementTree.ParseError, subprocess.SubprocessError) as err:
        cli.error(str(err))

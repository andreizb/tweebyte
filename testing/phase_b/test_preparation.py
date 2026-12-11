import csv
from contextlib import nullcontext, redirect_stderr
import io
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import UUID
from zipfile import ZipFile

from admission import adapter_trace, effective_isolation, observe_profile
import ai_routes
from ai_routes import response_tokens, statement_counts, verify_case as verify_ai_case
from directory_inventory import CASES as DIRECTORY_CASES, append_directory, oracle_transport_logins
from check_micronaut_users import classify_batch, loaded_libraries as micronaut_classes
from check_standalone_shelves import check_tls_log, isolation_rows, run_container
from check_xa_recovery import confirm_named_writes, verify_crash
from check_quarkus_service import loaded_clients
from combined_inventory import native_row as quarkus_workload_row, qualified_routes
import quarkus_calls
from quarkus_inventory import gateway_contract as quarkus_gateway_contract
from app_instances import access_counts, checked_media_resets, routed_changes
from binlog_local import parse_channel, parse_position
from build_images import portable_tag
from catalog import ENGINES, ROLES, ROOT, gateways, workloads
from check_gateway_collections import host_port
from check_gateway_social import check_fetch_trace, direct_jooq_collections, mapped_collections, media_driver_calls, repository_entries, wait_for_interaction_restart
from check_target import check as check_target, verify_fixture
from check_users import JDK, MEDIA_METHODS, caller_entries
from compare_instances import checked_cucumber, checked_isolation, checked_standby
from innodb_standby import network_address, replay as binlog_replay
from image_bundle import pack_role, verify_media_journey
from import_images import install as import_images
from cucumber import feature_results, select_revision, source_tree, wait_for_fixture
from paths import write as write_paths
from estimate import estimate
from effort import activities
from fixture import DOWNLOAD, PREVIEW, generate
from conditional_trial import canonical, fixture_identity
from journeys import checked_tree, common_feature_rows, dimensions, matched_websites, observed as observed_journeys, partitioned
from inspect_workloads import verified_cases
from jmeter_runtime import artifact
from render import render, runtime, service_tls
from workload_config import prepare
import xml.etree.ElementTree as ET
from plan import budgets, collection_outcome, configure, gateway_receipts, inventory, isolation
from pg_standby import verify_passive, website_statements
from pg_route_probe import verify as verify_pg_pair, wal_position
from external_topology import service_read as external_service_read
from db_client import command as vendor_command
import workload_isolation
from website_matrix import register as register_website_family, reusable as reusable_website, run_batch, run_case as run_website_case
from website_evidence import selection as website_selection
from register import MICRONAUT_HOST, PINS, QUARKUS_PLATFORMS, file_sha, gateway_libraries, required, same_bytes, verify, verify_contents

TOKEN = UUID("abe3af09-c903-461e-bf12-a6e30958682e")


class PreparationTests(unittest.TestCase):
    def test_restarted_member_uses_its_current_tls_port_and_checks_the_service_identity(self):
        identity = object()
        edge = SimpleNamespace(edge="https://edge", trust=object())
        urls = ["https://127.0.0.1:4000", "https://127.0.0.1:4001"]
        with patch("check_gateway_social.process_url", side_effect=urls), \
                patch("check_gateway_social.http", side_effect=[(200, {"paths": {}}),
                      (200, {"paths": {"/replies/tweet/{tweetId}/count": {}}})]) as probe, \
                patch("check_gateway_collections.docker", return_value="true"), patch("check_gateway_collections.time.sleep"):
            self.assertEqual(wait_for_interaction_restart(edge, "member-one", identity), urls)
        self.assertEqual([call.args for call in probe.call_args_list], [(url + "/v3/api-docs",) for url in urls])
        self.assertTrue(all(call.kwargs["context"] is identity for call in probe.call_args_list))

    def test_quarkus_inventory_requires_distinct_selected_releases_and_all_engine_routes(self):
        for platforms in ((), ("4.0.2", "4.0.2"), ("unknown",)):
            with self.subTest(platforms=platforms), self.assertRaisesRegex(ValueError, "distinct registered"):
                qualified_routes([], platforms)
        with self.assertRaisesRegex(ValueError, "seven verified routes"):
            qualified_routes([], ("4.0.2",))

    def test_quarkus_mixed_workload_combines_two_routes_from_one_qualified_runtime(self):
        common = dict(engine="mysql", platform="4.0.1", application_commit="source", gateway_sha256="gateway",
                      service_sha256="service", archive_sha256="archive", gateway_receipt="gateway.json",
                      gateway_receipt_sha256="receipt", server="MySQL", server_image="image", jdk="25", tree_sha256="tree",
                      loaded_libraries="{}", loaded_sql_clients="{}", session_class="session", session_method_threads="{}",
                      executor_receipt="executor.json", executor_recording_sha256="recording")
        read = {**common, "route": "GET /catalog", "route_threads": json.dumps({"platform eventloop-0": 1})}
        write = {**common, "route": "PUT /shelves/{id}", "route_threads": json.dumps({"platform eventloop-1": 1})}
        merged = quarkus_workload_row({"workload": "collections-mixed"}, [read, write])
        self.assertEqual(merged["gateway_case"], "GET /catalog, PUT /shelves/{id}")
        self.assertEqual(merged["executor"], "platform eventloop-0, platform eventloop-1")
        write["archive_sha256"] = "different"
        with self.assertRaisesRegex(ValueError, "different packages"):
            quarkus_workload_row({}, [read, write])

    def test_quarkus_callers_require_real_thread_identity_at_each_resource_and_provider_method(self):
        platform = "4.0.1"
        provider = quarkus_calls.SESSION[platform]
        events = []
        for owner, names in ((quarkus_calls.RESOURCE, quarkus_calls.ROUTES), (provider, quarkus_calls.OPERATIONS)):
            for name in sorted(names):
                events.append({"type": "jdk.MethodTrace", "values": {
                    "method": {"type": {"name": owner.replace(".", "/")}, "name": name},
                    "eventThread": {"javaName": "caller", "virtual": False}}})
        calls = quarkus_calls.observed(events, platform)
        self.assertEqual(calls[provider]["find"], {"platform caller": 1})
        first = events[0]["values"]
        first["eventThread"]["virtual"] = True
        self.assertEqual(quarkus_calls.observed(events, platform)[quarkus_calls.RESOURCE][first["method"]["name"]],
                         {"virtual caller": 1})
        with self.assertRaisesRegex(ValueError, "lacks method entries"):
            quarkus_calls.observed(events[1:], platform)
        with self.assertRaisesRegex(ValueError, "lacks method entries"):
            quarkus_calls.observed(events, "3.40.2")
        first["eventThread"].pop("virtual")
        with self.assertRaisesRegex(ValueError, "caller identity"):
            quarkus_calls.observed(events, platform)

    def test_native_website_resume_preserves_failed_attempts_and_reuses_only_verified_receipts(self):
        with tempfile.TemporaryDirectory() as work:
            base = Path(work) / "spring-jpa-postgresql-platform"
            base.mkdir()
            failed = base / "receipt.json"
            failed.write_text('{"error":"interrupted"}')
            partial = base.with_name(base.name + "-attempt-2") / "receipt.json"
            partial.parent.mkdir()
            partial.write_text('{"cucumber":')
            passing = base.with_name(base.name + "-attempt-3") / "receipt.json"
            matrix = {"cases": {base.name: ["python3", "qualification.py", "--out", str(base)]}}
            def execute(argv, **kwargs):
                target = Path(argv[argv.index("--out") + 1])
                target.mkdir()
                (target / "receipt.json").write_text('{"cucumber":{"passed":true}}')
                return subprocess.CompletedProcess(argv, 0)
            def recheck(path, *args):
                return path.is_file() if path == passing else reusable_website(path, *args)
            with patch("website_matrix.subprocess.run", side_effect=execute) as launch, patch("website_matrix.reusable", side_effect=recheck):
                latest = run_website_case(matrix, base.name, True)
                self.assertEqual(latest, passing)
                self.assertEqual(failed.read_text(), '{"error":"interrupted"}')
                self.assertEqual(partial.read_text(), '{"cucumber":')
                self.assertEqual(run_website_case(matrix, base.name, True), latest)
                with self.assertRaisesRegex(ValueError, "already exist"):
                    run_website_case(matrix, base.name, False)
                self.assertEqual(launch.call_count, 1)

    def test_native_website_batch_keeps_independent_outcomes_and_unavailable_dialects(self):
        manifest = {"application_commit": "app", "cucumber_commit": "suite", "fixture_id": str(TOKEN),
                    "cases": {"a": ["--engine", "postgresql"], "b": ["--engine", "sqlserver"], "c": ["--engine", "mysql"]},
                    "unavailable": [{"case": "jooq-sqlserver-reactive"}, {"case": "jooq-oracle-reactive"}]}
        with tempfile.TemporaryDirectory() as work:
            receipt = Path(work) / "receipt.json"
            receipt.write_text("completed")
            with patch("website_matrix.run_case", side_effect=[ValueError("incomplete"), receipt]) as launch, redirect_stderr(io.StringIO()):
                result = run_batch(manifest, ["postgresql", "sqlserver"], True)
            self.assertEqual([call.args[1] for call in launch.call_args_list], ["a", "b"])
            self.assertEqual(result["cases"]["a"], {"status": "failed", "error": "incomplete"})
            self.assertEqual(result["cases"]["b"], {"status": "passed", "receipt": str(receipt.resolve()), "sha256": file_sha(receipt)})
            self.assertEqual(result["unavailable"], manifest["unavailable"][:1])

    def test_candidate_website_requires_every_selected_source_hash_and_feature_result(self):
        source = {"first.feature": "a" * 64, "second.feature": "b" * 64}
        cases = {"first.feature": {"first:2": "Create", "first:8": "Read"}, "second.feature": {"second:2": "Edit"}}
        executed = [{"feature": feature, "cucumber_selector": selector, "scenario": title}
                    for feature, by_selector in cases.items() for selector, title in by_selector.items()]
        complete = {"features": ["all"], "feature_sha256": source}
        self.assertEqual(website_selection(complete, source, cases, executed), "full")
        first = {"features": ["first.feature"], "feature_sha256": {"first.feature": source["first.feature"]}}
        self.assertEqual(website_selection(first, source, cases, executed[:2]), "selected")
        for suite, rows in ((complete, executed[:1]), ({**first, "features": ["all"]}, executed[:1]),
                            ({**first, "features": ["first.feature"] * 2}, executed[:1]),
                            ({**first, "feature_sha256": {"first.feature": "c" * 64}}, executed[:1]),
                            (complete, executed[1:]), (first, executed[:1] * 2),
                            (complete, [*executed[:2], {**executed[2], "scenario": "A different example"}])):
            with self.assertRaisesRegex(ValueError, "registered Git tree"):
                website_selection(suite, source, cases, rows)

    def test_common_feature_preserves_the_size_and_evidence_of_each_original_suite(self):
        common, extra = "tweet/edit.feature", "user/read.feature"
        hashes = {common: "a" * 64, extra: "b" * 64}
        cases = {common: {"tweet:1": "Edit"}, extra: {"user:2": "Read"}}
        rows = [{"feature": name, "cucumber_selector": selector, "scenario": title}
                for name, items in cases.items() for selector, title in items.items()]
        full = {"features": ["all"], "feature_sha256": hashes, "completed": 2}
        partial = {"features": [common], "feature_sha256": {common: hashes[common]}, "completed": 1}
        for suite, reports, scope in ((full, rows, "full"), (partial, rows[:1], "selected")):
            self.assertEqual(common_feature_rows(suite, (hashes, cases), reports, common),
                             [{**rows[0], "original_suite_scope": scope, "original_suite_scenarios": len(reports)}])
        with self.assertRaisesRegex(ValueError, "registered Git tree"):
            common_feature_rows(full, (hashes, cases), rows[:1], common)
        with self.assertRaisesRegex(ValueError, "requested feature is missing"):
            common_feature_rows(partial, (hashes, cases), rows[:1], extra)

    def test_isolation_peers_need_two_physical_sessions_and_a_clean_rollback(self):
        requested = "READ UNCOMMITTED"
        pending = "uncommitted " + requested
        header = "ISO-FIELDS\trequested\tsession\tisolation\trcsi\tsnapshot\tvisibility\tschema\n"
        with tempfile.TemporaryDirectory() as work:
            log = Path(work) / "probe.log"
            for engine, schema, level, reread, seen in (
                    ("postgresql", "public", "read uncommitted", "new", "start"),
                    ("mysql", "tb_tweet", "READ-UNCOMMITTED", "same", pending)):
                prefix = header + f"ISO\t{requested}\t3\t{level}\t0\t0\t{reread}\t{schema}\n"
                for reader, actual, restored, accepted in (
                        ("2", seen, "start", True), ("1", seen, "start", False),
                        ("2", "unexpected", "start", False), ("2", seen, pending, False)):
                    log.write_text(prefix + "\t".join(("ISO-PEER", requested, "1", reader, level, "0", "0",
                                                        schema, "start", pending, actual, restored)) + "\n")
                    if accepted:
                        row, = isolation_rows(engine, "stage", log, [requested], schema, True)
                        self.assertEqual(row["uncommitted_peer"]["visible"], engine == "mysql")
                    else:
                        with self.assertRaises(ValueError):
                            isolation_rows(engine, "stage", log, [requested], schema, True)
                log.write_text(prefix)
                with self.assertRaisesRegex(ValueError, "missing or unexpected"):
                    isolation_rows(engine, "stage", log, [requested], schema, True)

    def test_isolation_replay_checks_rereads_and_sqlserver_snapshot_configuration(self):
        with tempfile.TemporaryDirectory() as work:
            log = Path(work) / "probe.log"
            header = "ISO-FIELDS\trequested\tsession\tisolation\trcsi\tsnapshot\tvisibility\tschema\n"
            log.write_text(header + "ISO\tREAD UNCOMMITTED\t1\tread uncommitted\t0\t0\toriginal\tpublic\n")
            with self.assertRaisesRegex(ValueError, "committed-peer control"):
                isolation_rows("postgresql", "stage", log, ["READ UNCOMMITTED"], "public")
            log.write_text(header + "ISO\tREAD COMMITTED RCSI\t1\t2\t2\t1\tsame\tdbo\n")
            with self.assertRaisesRegex(ValueError, "row-versioning options"):
                isolation_rows("sqlserver", "mutiny", log, ["READ COMMITTED RCSI"], "dbo")

    def test_tls_controls_distinguish_hostname_and_trust_failures(self):
        with tempfile.TemporaryDirectory() as work:
            log = Path(work) / "control.log"
            for label, message in (("wrong-root", "PKIX path building failed"),
                                   ("wrong-host", "No subject alternative DNS name matching alternate found.")):
                log.write_text(message + "\n")
                check_tls_log(label, log)
                other = "wrong-host" if label == "wrong-root" else "wrong-root"
                with self.assertRaisesRegex(ValueError, "missing TLS"):
                    check_tls_log(other, log)
            log.write_text("SSL handshake failed\n")
            for label in ("alias-ca", "wrong-host", "wrong-root"):
                with self.assertRaisesRegex(ValueError, "missing TLS"):
                    check_tls_log(label, log)

    def test_standalone_timeout_closes_only_its_own_container(self):
        with tempfile.TemporaryDirectory() as work:
            for cid in ("c" * 64, "invalid"):
                def dispatch(argv, **kwargs):
                    if argv[1] == "run":
                        Path(argv[argv.index("--cidfile") + 1]).write_text(cid)
                        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
                    return subprocess.CompletedProcess(argv, 0)
                with patch("check_standalone_shelves.subprocess.run", side_effect=dispatch) as run:
                    with self.assertRaises(subprocess.TimeoutExpired):
                        run_container(["docker", "run", "--rm", "fixture"], Path(work) / "test.log", {}, 5)
                    cleanup = [call.args[0] for call in run.call_args_list[1:]]
                    self.assertEqual(cleanup, [["docker", "rm", "-fv", cid]] if len(cid) == 64 else [])

    def test_native_micronaut_checks_host_bytes_classifiers_and_loaded_sources(self):
        pg = "org.postgresql:r2dbc-postgresql"
        deps, libs = [], {}
        for ga, spec in (MICRONAUT_HOST | {pg: {"version": PINS["drivers"]["postgresql"][pg], "sha256": "a" * 64}}).items():
            group, artifact = ga.split(":")
            classifier = spec.get("classifier", "")
            version = spec["version"]
            suffix = "-" + classifier if classifier else ""
            deps.append(dict(groupId=group, artifactId=artifact, version=version, classifier=classifier, scope="runtime"))
            libs[f"lib/{artifact}-{version}{suffix}.jar"] = spec["sha256"]
        with tempfile.TemporaryDirectory() as work:
            tree = Path(work) / "tree.json"
            def register():
                tree.write_text(json.dumps(dict(groupId="test", artifactId="directory", version="1", children=deps)))
                return verify_contents(libs, {}, tree, "micronaut-native", "postgresql", "user")
            reg = register()
            net = "io.netty:netty-transport"
            member = reg["shared"][net]["path"]
            with patch.dict(libs, {member: "b" * 64}), self.assertRaisesRegex(ValueError, "JAR digest"):
                register()
            with patch.dict(libs, {"other/" + member: libs[member]}), self.assertRaisesRegex(ValueError, "one packaged"):
                register()
            del libs[member]
            with self.assertRaisesRegex(ValueError, "one packaged"):
                register()
            libs[member] = MICRONAUT_HOST[net]["sha256"]
            classified = next(d for d in deps if d["classifier"])
            with patch.dict(classified, {"classifier": "different"}), self.assertRaisesRegex(ValueError, "classifier differs"):
                register()
            log = Path(work) / "classes.log"
            classes = {pg: "io.r2dbc.postgresql.PostgresqlConnection", "io.r2dbc:r2dbc-pool": "io.r2dbc.pool.ConnectionPool",
                       "io.micronaut.data:micronaut-data-r2dbc": "io.micronaut.data.r2dbc.operations.DefaultR2dbcRepositoryOperations",
                       "io.micronaut:micronaut-http-server-netty": "io.micronaut.http.server.netty.NettyHttpServer",
                       net: "io.netty.channel.EventLoop", "io.projectreactor:reactor-core": "reactor.core.publisher.Flux",
                       "io.projectreactor.netty:reactor-netty-core": "reactor.netty.resources.ConnectionProvider"}
            lines = [f"[info][class,load] {cls} source: file:/bundle/{reg['shared'][ga]['path']}" for ga, cls in classes.items()]
            log.write_text("\n".join(lines))
            self.assertEqual(set(classes), micronaut_classes(reg, "postgresql", log, "/bundle").keys())
            log.write_text("\n".join([*lines, "[info][class,load] io.netty.channel.EventLoop source: file:/extra.jar"]))
            with self.assertRaisesRegex(ValueError, "loaded sources"):
                micronaut_classes(reg, "postgresql", log, "/bundle")

    def test_native_website_matrix_rejects_mixed_shared_bytes_and_changed_trees(self):
        digest, other = "a" * 64, "b" * 64
        data = {"packages": {"app.jar": digest}, "tree_sha256": digest,
                "shared": {"shared:lib": {"version": "1", "sha256": digest}}}
        roles = ("gateway", *ROLES)
        bundles = {"spring-jpa-" + role: data for role in roles}
        registered = {"bundles": bundles, "profiles": [{"engine": "postgresql", "package_check": "passed"}]}
        with tempfile.TemporaryDirectory() as work, patch("website_matrix.matrix", return_value=registered):
            root = Path(work)
            (root / "source-commit.txt").write_text("revision\n")
            (root / "package-register.json").write_text(json.dumps(registered))
            images = root / "images.json"
            image = {"format": 2, "host": "spring-jpa", "source_commit": "revision", "jdk_image": JDK, "jdk": PINS["jdk"],
                     "roles": {role: {"app_sha256": digest, "tree_sha256": digest, "platforms": ["linux/amd64", "linux/arm64"]} for role in roles}}
            images.write_text(json.dumps(image))
            self.assertCountEqual(("spring-jpa", "entity-manager", "hibernate-session"),
                                  register_website_family("revision", "spring-jpa", root, images, {}))
            with self.assertRaisesRegex(ValueError, "shared dependency bytes differ"):
                register_website_family("revision", "spring-jpa", root, images, {"shared:lib": {"version": "1", "sha256": other}})
            image["roles"]["tweet"]["tree_sha256"] = other
            images.write_text(json.dumps(image))
            with self.assertRaisesRegex(ValueError, "dependency tree differs"):
                register_website_family("revision", "spring-jpa", root, images, {})

    def test_ai_tool_requires_the_user_read_at_its_stream_position(self):
        words = ["Here's", "a", "quick", "recap"]
        tokens = [*words[:2], "[tool:reader1]", *words[2:]]
        read = {"role": "user", "driver_events": 1, "statement_creations": 1,
                "repository_or_store_methods": ["UserRepository.findById"]}
        verify_ai_case("W2-sse", tokens, "reader1", {"user-1": read})
        for processes in ({}, {"a": read, "b": read}, {"tweet": {**read, "role": "tweet"}}):
            with self.assertRaises(ValueError):
                verify_ai_case("W2-sse", tokens, "reader1", processes)
        with self.assertRaises(ValueError):
            verify_ai_case("W2-sse", [*words, "[tool:reader1]"], "reader1", {"user": read})
        with self.assertRaises(ValueError):
            verify_ai_case("W1-sse", words, "reader1", {"user": read})

    def test_ai_qualification_records_only_the_three_data_processes_and_rechecks_response_bytes(self):
        words = ["Here's", "a", "quick", "recap"]
        edge = SimpleNamespace(ids={"owner": str(TOKEN)}, tokens={"owner": "synthetic"}, edge="http://fixture.test", trust=None)
        server = SimpleNamespace(engine="postgresql", sql=lambda *_: "reader1")
        proof = {"fixture_id": str(TOKEN), "jdk_image": JDK, "caller_observations": {role: {"driver_calls": 1} for role in ROLES},
                 "loaded": {role: {"driver": {"path": "lib/physical.jar"}} for role in ROLES}}
        def reply(request, **_):
            buffered = request.full_url.endswith("/buffered")
            tokens = [*words[:2], "[tool:reader1]", *words[2:]] if request.full_url.endswith("with-tool") else words
            content_type = "application/json" if buffered else "text/event-stream"
            body = json.dumps({"response": " ".join(tokens)}).encode() if buffered else "".join("data:" + s + "\n\n" for s in tokens).encode()
            return nullcontext(SimpleNamespace(status=200, headers=SimpleNamespace(get_content_type=lambda: content_type), read=lambda: body))
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            nodes = {"gateway": [("gateway", root / "gateway")]}
            for role in ROLES:
                (root / role).mkdir()
                nodes[role] = [(role, root / role)]
            def recording(role, recording_name, filename):
                (root / role / filename).write_bytes(b"synthetic recording")
                if role == "user" and recording_name == "ai-W2-sse":
                    return [{"layer": "driver", "jar": "file:/lib/physical.jar"},
                            {"layer": "repository", "owner": "UserRows", "method": "findById"}]
                return []
            with patch("ai_routes.urlopen", side_effect=reply), patch("check_gateway_social.diagnostic") as start, \
                    patch("check_gateway_social.recorded_calls", side_effect=recording):
                proof["ai_database"] = ai_routes.check(nodes, edge, server, proof, root)
            self.assertEqual(12, start.call_count)
            self.assertEqual(set(ROLES), {args.args[0] for args in start.call_args_list})
            for case in ai_routes.ROUTES:
                self.assertEqual("passed", ai_routes.evidence(proof, root / "receipt.json", case)[0])
            (root / "ai-W1-buffered.body").write_bytes(b'{"response":"truncated"}')
            with self.assertRaisesRegex(ValueError, "original AI response differs"):
                ai_routes.evidence(proof, root / "receipt.json", "W1-buffered")

    def test_ai_checks_require_complete_tokens_and_the_registered_physical_driver(self):
        body = b": keepalive\r\n\r\ndata:word \r\n\r\ndata: [tool:reader1]\r\n\r\n"
        self.assertEqual(["word", "[tool:reader1]"], response_tokens("W2-sse", "text/event-stream", body))
        self.assertEqual(["one", "two"], response_tokens("W1-buffered", "application/json", b'{"response":"one two "}'))
        for invalid in (body.rstrip(), b"data:a\ndata:b\n\n", b"data:\n\n"):
            with self.assertRaises(ValueError):
                response_tokens("W1-sse", "text/event-stream", invalid)
        with self.assertRaises(ValueError):
            response_tokens("W0-sse", "application/json", b"{}")
        statement = {"layer": "driver", "jar": "file:/app/lib/physical.jar"}
        connection = {"layer": "workload-connection"}
        for event in (statement, connection):
            with self.assertRaisesRegex(ValueError, "unexpectedly touched"):
                statement_counts([event], "physical.jar", False)
        with self.assertRaisesRegex(ValueError, "different physical driver"):
            statement_counts([statement], "other.jar", True)
        self.assertEqual(statement_counts([statement, connection], "physical.jar", True)["driver_events"], 1)
        from register import SQL_DISPATCH
        dispatch = dict(layer="driver", jar="file:/app/lib/shared.jar", owner=SQL_DISPATCH[1], method="execute")
        observed = statement_counts([dispatch, statement], "physical.jar", True, "shared.jar")
        self.assertEqual((1, 1), (observed["driver_events"], observed["shared_client_events"]))
        for invalid in (dict(dispatch, method="unknown"), dict(dispatch, jar="file:/app/lib/stale.jar")):
            with self.assertRaisesRegex(ValueError, "unregistered SQL dispatch"):
                statement_counts([invalid], "physical.jar", True, "shared.jar")
        with self.assertRaisesRegex(ValueError, "unexpectedly touched"):
            statement_counts([dispatch], "physical.jar", False, "shared.jar")

    def test_exited_primary_stops_only_its_assigned_functional_runner(self):
        state = {"Status": "exited", "ExitCode": 139, "OOMKilled": False}
        timeout = subprocess.TimeoutExpired("docker run", 5)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "cucumber.cid"
            for value in (None, "another-suite", "c" * 64):
                with self.subTest(value=value):
                    if value:
                        path.write_text(value)
                    runner = Mock()
                    runner.wait.side_effect = [timeout, 143]
                    with patch("cucumber.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=json.dumps(state))) as docker:
                        result = wait_for_fixture(runner, "primary", path)
                    commands = [c.args[0] for c in docker.call_args_list]
                    if value == "c" * 64:
                        self.assertEqual(state, result)
                        self.assertEqual(["docker", "stop", "--timeout", "3", value], commands[-1])
                    else:
                        self.assertIsNone(result)
                        self.assertEqual(1, len(commands))
            runner = Mock()
            runner.wait.return_value = 0
            with patch("cucumber.subprocess.run") as docker:
                self.assertIsNone(wait_for_fixture(runner, "primary", path))
                docker.assert_not_called()

    def test_selected_cucumber_revision_identifies_its_suite_before_startup(self):
        self.assertIsNone(select_revision(None, None))
        with self.assertRaisesRegex(ValueError, "requires --cucumber"):
            select_revision(None, "HEAD")
        with self.assertRaisesRegex(ValueError, "unknown Cucumber harness revision"):
            select_revision([], "--help")
        commit = select_revision([], "HEAD")
        tree = source_tree(commit)
        self.assertEqual(tree, checked_tree({"harness_commit": commit}))
        with self.assertRaisesRegex(ValueError, "differs from the selected"):
            checked_tree({"harness_commit": commit, "harness_tree": "0" * len(tree)})

    def test_image_qualification_requires_both_media_reference_readbacks(self):
        stored = {"verified_by_sql": True, "media_ids": [DOWNLOAD, PREVIEW, DOWNLOAD]}
        for references in ({}, {"tweet": [DOWNLOAD, PREVIEW]}, {"tweet": [DOWNLOAD, PREVIEW], "interaction": [PREVIEW]},
                           {"tweet": [DOWNLOAD, PREVIEW], "interaction": [DOWNLOAD, PREVIEW]},
                           {"tweet": [DOWNLOAD, PREVIEW], "interaction": [DOWNLOAD, DOWNLOAD, PREVIEW]}):
            with self.assertRaisesRegex(ValueError, "media-reference views"):
                verify_media_journey({"result": {**stored, "media_references": references}})
        verify_media_journey({"result": {**stored, "media_references": {"tweet": [DOWNLOAD, PREVIEW],
                                                                         "interaction": [PREVIEW, PREVIEW, DOWNLOAD]}}})

    def test_cross_engine_website_requires_every_engine_on_the_same_api_and_caller(self):
        complete = {("spring-jpa", engine, "virtual"): None for engine in ENGINES}
        incomplete = dict(complete)
        del incomplete["spring-jpa", "oracle", "virtual"]
        for records in (incomplete, {**incomplete, ("spring-jpa", "oracle", "platform"): None},
                        {**incomplete, ("entity-manager", "oracle", "virtual"): None}):
            output = io.StringIO()
            with patch("journeys.gateway_receipts", return_value=records), self.assertRaisesRegex(ValueError, "every supported engine"):
                matched_websites(csv.writer(output), [])
            self.assertEqual("", output.getvalue())

        stage = {("hibernate-stage", "postgresql", "reactive"): None}
        for records in (stage, {**stage, ("hibernate-mutiny", "mysql", "reactive"): None},
                        {**stage, ("spring-r2dbc", "postgresql", "reactive"): None}):
            with patch("journeys.gateway_receipts", return_value=records), self.assertRaisesRegex(ValueError, "both Hibernate"):
                matched_websites(csv.writer(io.StringIO()), [], hibernate_pair=True)
        first = {("spring-jpa", "postgresql", "platform"): None}
        for records in (first, {**first, ("spring-jpa", "mysql", "virtual"): None},
                        {**first, ("entity-manager", "postgresql", "virtual"): None}):
            with patch("journeys.gateway_receipts", return_value=records), self.assertRaisesRegex(ValueError, "platform and virtual"):
                matched_websites(csv.writer(io.StringIO()), [], caller_pair=True)

    def test_scoped_migration_effort_excludes_idle_gaps_and_keeps_parallel_actors_separate(self):
        header = "id,arm,actor,kind,activity,started_at,ended_at\n"
        rows = ("s,shared,dev,human,setup,2026-01-03T11:00:00+02:00,2026-01-03T09:05:00Z\n"
                "b,adapter,dev,human,edit,2026-01-03T09:05:00Z,2026-01-03T09:08:00Z\n"
                "v,adapter,runner,tool,verify,2026-01-03T09:06:00Z,2026-01-03T09:09:00Z\n"
                "c,direct,dev,human,edit,2026-01-03T11:30:00Z,2026-01-03T11:32:00Z\n")
        proof = activities((header + rows).encode())
        self.assertEqual(proof["entries"], 4)
        self.assertEqual(proof["recorded_seconds"], {"shared": {"human": 300}, "adapter": {"human": 180, "tool": 180},
                                                     "direct": {"human": 120}})
        for bad in (rows.replace("09:05:00Z,2026-01-03T09:08", "09:04:59Z,2026-01-03T09:08"),
                    rows.replace("c,direct", "b,direct"), rows.replace("11:32:00Z", "11:32:00"),
                    rows.replace("direct,dev,human", "direct,dev,tool"), rows.replace("11:32:00", "11:29:00")):
            with self.subTest(rows=bad), self.assertRaises(ValueError):
                activities((header + bad).encode())

    def test_native_micronaut_batch_accounts_for_each_driver_statement(self):
        def statement(*methods):
            return {"stackTrace": {"frames": [{"method": {"type": {"name": cls}, "name": method}} for cls, method in methods]}}
        select = statement(("io/micronaut/data/r2dbc/operations/DefaultR2dbcRepositoryOperations", "executeAndMapEachRowNullable"))
        start = statement(("oracle/r2dbc/impl/OracleConnectionImpl", "beginTransaction"),
                          ("io/micronaut/data/r2dbc/transaction/DefaultR2dbcReactorTransactionOperations", "beginTransaction"))
        self.assertEqual(classify_batch([select], "postgresql"), (1, 0))
        self.assertEqual(classify_batch([start, select], "oracle"), (1, 1))
        for calls in ([select, select], [start, start, select], [select, statement(("app/Other", "beginTransaction"))],
                      [select, statement(("oracle/r2dbc/impl/OracleConnectionImpl", "beginTransaction"))]):
            with self.assertRaises(ValueError):
                classify_batch(calls, "oracle")
        with self.assertRaises(ValueError):
            classify_batch([start, select], "postgresql")

    def test_native_micronaut_inventory_scopes_user_routes_and_keeps_unfrozen_arms_open(self):
        buf = io.StringIO()
        append_directory(csv.writer(buf), [], None)
        rows = list(csv.reader(io.StringIO(buf.getvalue())))
        self.assertEqual(len(rows), len(ENGINES) * len(DIRECTORY_CASES) * 3)
        self.assertTrue(all(len(r) == 27 and r[8] == "user" for r in rows))
        self.assertEqual({r[7] for r in rows if r[7]}, {"throughput-user-summary"})
        self.assertTrue(all(r[14] == "receipt required" for r in rows if r[4] == "A"))
        self.assertTrue(all(r[14] == "" and "frozen" in r[12] for r in rows if r[4] in ("B", "C")))

    def test_oracle_transport_inventory_requires_real_logins_from_each_application_process(self):
        processes = {"user-1", "user-2"}
        counts = {"user-1": {"tcps": 2}, "user-2": {"tcps": 1}}
        receipt = {"engine": "oracle", "oracle_tcps": {"application_logins": counts}}
        self.assertEqual(json.loads(oracle_transport_logins(receipt, processes)), counts)
        self.assertEqual(oracle_transport_logins({"engine": "oracle"}, processes), "")
        for invalid in ({"user-1": {"tcps": 2}}, {**counts, "user-2": {"tcps": 1, "tcp": 1}},
                        {**counts, "user-2": {"tcps": 0}}, {**counts, "user-2": {"tcps": True}}):
            with self.assertRaisesRegex(ValueError, "every data process"):
                oracle_transport_logins({"engine": "oracle", "oracle_tcps": {"application_logins": invalid}}, processes)

    def test_replica_comparison_rejects_the_version_before_binlog_configuration(self):
        standby = {"standby_image": "mariadb-image", "primary_container": "one", "standby_container": "two",
                   "primary_version": "11.4.13-log", "standby_version": "11.4.13-log"}
        receipt = {"engine": "mariadb", "db_image": "mariadb-image", "db_version": "11.4.13", "app_topology": {"standby": standby}}
        with self.assertRaisesRegex(ValueError, "mariadb server versions differ"):
            checked_standby(receipt)

    def test_database_peer_uses_the_named_or_id_selected_interface(self):
        interfaces = {"bridge": {"NetworkID": "1" * 64, "IPAddress": "172.17.0.2"},
                      "tb-edge-fixture": {"NetworkID": "2" * 64, "IPAddress": "172.21.0.7"}}
        with patch("innodb_standby.docker", return_value=json.dumps(interfaces)):
            for network in ("tb-edge-fixture", "2" * 64):
                self.assertEqual(network_address("db", network), "172.21.0.7")
            with self.assertRaisesRegex(ValueError, "distinct address"):
                network_address("db", "other")

    def test_resident_media_detects_a_driver_call_and_cold_media_requires_the_registered_driver(self):
        event = {"layer": "driver", "jar": "/app/lib/db.jar!/"}
        self.assertEqual(media_driver_calls([event], "db.jar", False), 1)
        self.assertEqual(media_driver_calls([], "db.jar", True), 0)
        with self.assertRaisesRegex(ValueError, "cold media request"):
            media_driver_calls([event], "different.jar", False)
        for layer in ("driver", "workload-connection"):
            with self.subTest(layer=layer), self.assertRaisesRegex(ValueError, "resident media"):
                media_driver_calls([{**event, "layer": layer}], "different.jar", True)

    def test_paired_website_reports_reject_partial_scenarios_cache_resets_and_modified_reports(self):
        counts = {"a.feature": 2}
        suite = {"passed": True, "exit_code": 0, "scenarios": 2, "completed": 2, "errors": 0, "failures": 0,
                 "skipped": 0, "feature_sha256": {"a.feature": "a" * 64}, "scenarios_by_feature": counts,
                 "media_cache_reset_urls": ["one", "two"], "media_cache_resets": {"user-1": 2, "user-2": 2},
                 "report_sha256": "a" * 64}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            checked_cucumber(suite, 2, path)
            for field, value in (("completed", 1), ("skipped", 1), ("media_cache_resets", {"user-1": 2})):
                with self.subTest(field=field), patch.dict(suite, {field: value}), self.assertRaises(ValueError):
                    checked_cucumber(suite, 2, path)
            (path / "cucumber").mkdir()
            (path / "cucumber/cucumber-report.json").write_text("[]")
            with self.assertRaisesRegex(ValueError, "retained Cucumber report"):
                checked_cucumber(suite, 2, path)

    def test_retained_isolation_stops_before_reading_another_recording_or_setting(self):
        role = ROLES[0]
        name = role + "-1"
        receipt = {"source_commit": "b" * 40, "jdk_image": workload_isolation.JDK, "engine": "mysql", "host": "spring-jpa",
                   "loaded": {role: {}}, "app_topology": {"instances_per_role": 1, "processes": {name: {"loaded": {}, "jfr_sha256": "a" * 64}}},
                   "isolation": {"requested": "READ COMMITTED", "expected_effective": "READ COMMITTED"}}
        with tempfile.TemporaryDirectory() as work, patch("workload_isolation.subprocess.check_output") as reader:
            path = Path(work) / "receipt.json"
            path.write_text(json.dumps(receipt))
            (path.parent / name).mkdir()
            (path.parent / name / "entries.jfr").write_bytes(b"other input")
            with self.assertRaisesRegex(ValueError, "different isolation"):
                workload_isolation.retained(path, "SERIALIZABLE")
            with self.assertRaisesRegex(ValueError, "original receipt"):
                workload_isolation.retained(path, "READ COMMITTED")
            reader.assert_not_called()

    def test_isolation_comparison_requires_each_selected_driver_and_actual_setting(self):
        names = [f"{role}-{i}" for role in ROLES for i in (1, 2)]
        row = {"source": "JDBC statement connection", "driver": "d.jar", "observations": 2, "raw": ["4"], "effective": "REPEATABLE READ"}
        witnesses = {n: dict(row) for n in names}
        receipt = {"engine": "mysql", "host": "spring-jpa", "loaded": {r: {"driver": {"path": "lib/d.jar"}} for r in ROLES},
                   "isolation": {"requested": "REPEATABLE READ", "expected_effective": "REPEATABLE READ", "workload_connections": witnesses}}
        self.assertEqual(checked_isolation(receipt, 2)["effective"], "REPEATABLE READ")
        for field, value in (("driver", "proxy.jar"), ("observations", 0), ("raw", ["4", "2"])):
            with self.subTest(field=field), patch.dict(witnesses[names[-1]], {field: value}), self.assertRaises(ValueError):
                checked_isolation(receipt, 2)
        del witnesses[names[-1]]
        with self.assertRaisesRegex(ValueError, "each data process"):
            checked_isolation(receipt, 2)

    def test_isolation_uses_the_physical_driver_and_every_observed_level(self):
        jdbc = {"layer": "driver", "jar": "/app/lib/driver.jar!/", "isolation": "1"}
        got = workload_isolation.observed([jdbc], "driver.jar", "spring-jpa", "postgresql", "READ COMMITTED", {})
        self.assertEqual((got["effective"], got["raw"]), ("READ COMMITTED", ["1"]))
        with self.assertRaisesRegex(ValueError, "expected READ COMMITTED"):
            workload_isolation.observed([jdbc, {**jdbc, "isolation": "8"}], "driver.jar", "spring-jpa", "postgresql", "READ COMMITTED", {})
        r2dbc = {**jdbc, "layer": "workload-connection", "isolation": "IsolationLevel{sql='REPEATABLE READ'}"}
        self.assertEqual(workload_isolation.observed([r2dbc], "driver.jar", "spring-r2dbc", "mysql", "REPEATABLE READ", {})["observations"], 1)
        with self.assertRaisesRegex(ValueError, "did not expose isolation"):
            workload_isolation.observed([{**r2dbc, "jar": "/app/lib/facade.jar"}], "driver.jar", "spring-r2dbc", "mysql", "REPEATABLE READ", {})

    def test_binlog_positions_and_channel_receipts_are_unambiguous(self):
        self.assertEqual(parse_position("tb-bin.000003\t270\t\t"), ("tb-bin.000003", 270))
        with self.assertRaisesRegex(ValueError, "binary log and position"):
            parse_position("bad/name\t270")
        self.assertEqual(parse_channel("Source_Host\tReplica_IO_Running\ndb\tYes"), {"Source_Host": "db", "Replica_IO_Running": "Yes"})
        self.assertEqual(parse_channel("Source_Host\tReplica_IO_Running\tChannel_Name\ndb\tYes\t\n")["Channel_Name"], "")
        with self.assertRaisesRegex(ValueError, "one disposable replication channel"):
            parse_channel("Source_Host\tReplica_IO_Running\ndb\tYes\ndb2\tNo")

    def test_replica_wait_must_agree_with_the_executed_file_and_position(self):
        primary = SimpleNamespace(engine="mysql")
        standby = SimpleNamespace(sql=lambda _: "0")
        base = {"Replica_IO_Running": "Yes", "Replica_SQL_Running": "Yes", "Source_Host": "user-service-db",
                "Source_SSL_Allowed": "Yes", "Source_SSL_Verify_Server_Cert": "Yes", "Source_Server_Id": "1",
                "Relay_Source_Log_File": "tb-bin.000009", "Exec_Source_Log_Pos": "270"}
        cases = (("tb-bin.000009", "269", False), ("other.000009", "370", False),
                 ("tb-bin.000009", "270", True), ("tb-bin.000010", "4", True))
        for filename, pos, ok in cases:
            after = {**base, "Relay_Source_Log_File": filename, "Exec_Source_Log_Pos": pos}
            with self.subTest(filename=filename, pos=pos), patch("innodb_standby.position", return_value=("tb-bin.000009", 270)), \
                    patch("innodb_standby.channel", side_effect=[base, after]):
                if ok:
                    self.assertEqual(binlog_replay(primary, standby)["executed_position"], int(pos))
                else:
                    with self.assertRaises(ValueError):
                        binlog_replay(primary, standby)

    def test_every_user_process_acknowledges_each_scenario_reset_once(self):
        with tempfile.TemporaryDirectory() as work:
            nodes = [(str(i), Path(work) / f"user-{i}") for i in (1, 2)]
            for _, directory in nodes:
                directory.mkdir()
                (directory / "requests.log").write_text("DELETE /media/cache?fixture_reset=1 204\nDELETE /media/cache?fixture_reset=2 204\n")
            self.assertEqual(checked_media_resets(nodes, 2), {"user-1": 2, "user-2": 2})
            (nodes[1][1] / "requests.log").write_text("DELETE /media/cache?fixture_reset=1 204\nDELETE /media/cache?fixture_reset=1 204\n")
            with self.assertRaisesRegex(ValueError, "user-2 did not acknowledge"):
                checked_media_resets(nodes, 2)

    def test_passive_standby_rejects_a_completed_or_still_open_service_connection(self):
        baseline = {"tb_" + r: {"sessions": 0, "active": 0} for r in ROLES}
        for observed in ({"sessions": 1, "active": 0}, {"sessions": 0, "active": 1}):
            with self.subTest(observed=observed), patch("pg_standby.application_sessions", return_value={**baseline, "tb_tweet": observed}):
                with self.assertRaisesRegex(ValueError, "passive standby served"):
                    verify_passive(None, None, baseline)

    def test_hot_standby_counts_only_application_sql_on_the_correct_database(self):
        tables = {r: {"things"} for r in ROLES}
        instances = {r: {"10.0.0.1": r + "-1"} for r in ROLES}
        lines = [f"tb-route tweebyte-{r}-standby tb_{r} [123@10.0.0.1] LOG:  execute <unnamed>: " + sql
                 for r in ROLES for sql in ("BEGIN READ ONLY", "select t.id from public.things t")]
        sql = "tb-route tweebyte-user-standby tb_user [4@10.0.0.1] LOG:  execute S_2: "
        self.assertEqual(website_statements(lines, "standby", tables, instances)["user"]["read_tables"], ["things"])
        for extra in ("update things set id=2", "select * from things for update", "delete from things"):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, "write or row lock"):
                website_statements(lines + [sql + extra], "standby", tables, instances)
        with self.assertRaisesRegex(ValueError, "write or row lock"):
            website_statements(lines + [sql + "with removed as (", "   delete from things returning id) select * from removed"], "standby", tables, instances)
        for extra in ("BEGIN", "create table things(id int)"):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                website_statements(lines + [sql + extra], "standby", tables, instances)
        for replacement in ("psql", "tweebyte-user-primary", "tweebyte-tweet-standby"):
            modified = [s.replace("tweebyte-user-standby", replacement) for s in lines]
            with self.subTest(tag=replacement), self.assertRaises(ValueError):
                website_statements(modified, "standby", tables, instances)
        instances["tweet"]["10.0.0.2"] = "tweet-2"
        with self.assertRaisesRegex(ValueError, "tweet"):
            website_statements(lines, "standby", tables, instances)

    def test_synchronous_preflight_identifies_the_actual_stream_and_replay_fence(self):
        stores = {name: {"jdbc": f"jdbc:postgresql://{name}:5432/tb_tweet"} for name in ("primary", "standby")}
        common = {"cluster": "1291540", "database": "tb_tweet", "port": 5432, "client_tls": "TLSv1.3", "version": "160015"}
        sender = {"address": "10.0.0.2", "tls": "TLSv1.3", "sync": "sync", "state": "streaming", "slot": None}
        primary = {**common, "address": "10.0.0.1", "recovery": False, "synchronous_names": "tweebyte_standby",
                   "senders": [sender], "flush": "2/00000002"}
        standby = {**common, "address": "10.0.0.2", "recovery": True, "read_only": "on", "name": "tweebyte_standby",
                   "receiver": {"state": "streaming", "slot": None}, "pause": "not paused", "replay": "1/FFFFFFFD"}
        self.assertEqual(verify_pg_pair(primary, standby, stores), 5)
        self.assertEqual(verify_pg_pair(primary, {**standby, "replay": "2/00000004"}, stores), 0)
        for change in ({"pause": "paused"}, {"cluster": "999"}, {"client_tls": None}, {"receiver": None},
                       {"read_only": "off"}, {"name": "other"}, {"database": "tb_user"}, {"address": "10.0.0.3"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify_pg_pair(primary, {**standby, **change}, stores)
        for changes in ({"senders": []}, {"senders": [sender, sender]}, {"synchronous_names": "*"},
                        {"senders": [{**sender, "sync": "async"}]}, {"senders": [{**sender, "tls": None}]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                verify_pg_pair({**primary, **changes}, standby, stores)
        named = {**sender, "address": "10.0.8.2", "slot": "website"}
        translated = {**standby, "receiver": {"state": "streaming", "slot": "website"}}
        self.assertEqual(verify_pg_pair({**primary, "senders": [named]}, translated, stores), 5)
        with self.assertRaises(ValueError):
            wal_position("2/100000000")

    def test_external_readers_require_the_named_replica_and_service_fixture(self):
        oracle = {"schema": "TB_TWEET"}
        dg = {"role": "PHYSICAL STANDBY", "databaseId": "123", "uniqueName": "WEBSITE_STANDBY"}
        ag = {"primary": "0", "groupDatabase": "group-id", "serverName": "secondary"}
        mssql = {"jdbc": "jdbc:sqlserver://reader:1433;databaseName=tb_tweet", "schema": "dbo"}
        sqlserver_client = {"SQLCMDSERVER": "reader", "SQLCMDDBNAME": "tb_tweet", "TWEEBYTE_SQLCMD_INTENT": "ReadOnly"}
        args, _ = vendor_command("sqlserver", environ=sqlserver_client)
        self.assertEqual(args[args.index("-K") + 1], "ReadOnly")
        primary = {"SQLCMDSERVER": "writer", "SQLCMDDBNAME": "tb_tweet", "SQLCMDUSER": "monitor"}
        args, _ = vendor_command("sqlserver", environ=primary)
        self.assertNotIn("-K", args)
        self.assertEqual(args[args.index("-U") + 1], "monitor")
        with self.assertRaisesRegex(ValueError, "ReadOnly"):
            vendor_command("sqlserver", environ={**primary, "TWEEBYTE_SQLCMD_INTENT": "ReadWrite"})
        for engine, store, identity, good, wrong in (
                ("oracle", oracle, dg, "PHYSICAL STANDBY|123|WEBSITE_STANDBY|READ ONLY WITH APPLY|FREEPDB1",
                 ("PRIMARY|123|WEBSITE_STANDBY|READ WRITE|FREEPDB1", "PHYSICAL STANDBY|123|WEBSITE_STANDBY|READ ONLY|FREEPDB1")),
                ("sqlserver", mssql, ag, "tb_tweet|secondary|group-id|0|READ_ONLY",
                 ("tb_tweet|secondary|different-group|0|READ_ONLY", "tb_tweet|other-server|group-id|0|READ_ONLY",
                  "tb_tweet|secondary|group-id|0|READ_WRITE"))):
            with self.subTest(engine=engine):
                client = Mock(return_value=good + "|1")
                result = external_service_read(engine, "tweet", store, TOKEN, {}, "standby", identity, client)
                self.assertEqual(result["table"], "tweets")
                statement = client.call_args.args[1]
                client.assert_called_once()
                self.assertIn("tweebyte_fixture", statement)
                self.assertIn("t.id=", statement)
                self.assertIn(str(TOKEN), statement)
                for response in wrong:
                    with self.assertRaisesRegex(ValueError, "unexpected"):
                        external_service_read(engine, "tweet", store, TOKEN, {}, "standby", identity, Mock(return_value=response + "|1"))
                with self.assertRaisesRegex(ValueError, "fixture marker"):
                    external_service_read(engine, "tweet", store, TOKEN, {}, "standby", identity, Mock(return_value=good + "|0"))

    def test_instance_distribution_uses_only_successful_business_requests_in_the_website_window(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            path = root / "requests.log"
            path.write_text("GET /v3/api-docs 200\nGET /actuator/metrics 200\nGET /user-service/users/1 401\n")
            first = access_counts("gateway", root, "gateway-1")
            self.assertFalse(first)
            path.write_text(path.read_text() + "GET /user-service/users/1 200\nPOST /tweet-service/tweets/2 200\n")
            last = access_counts("gateway", root, "gateway-1")
            with self.assertRaisesRegex(ValueError, "gateway instance 2"):
                routed_changes({"gateway": [first, first]}, {"gateway": [last, first]})
            change = routed_changes({"gateway": [first]}, {"gateway": [last]})["gateway"][0]
            self.assertEqual(change["by_route"], {"GET /users": 1, "POST /tweets": 1})
            with self.assertRaisesRegex(ValueError, "lost its HTTP access history"):
                routed_changes({"gateway": [last]}, {"gateway": [first]})
        with tempfile.TemporaryDirectory() as work, patch("app_instances.docker", return_value=
                '[r] 127.0.0.1 - - "GET /tweets/2 HTTP/1.1" 200 450\n[r] 127.0.0.1 - - "GET /actuator HTTP/1.1" 200 70'):
            self.assertEqual(access_counts("tweet", Path(work), "tweet-2"), {"GET /tweets": 1})

    def test_gateway_partitions_reject_overlap_missing_cases_and_changed_target(self):
        labels = ("scenario_status", "suite_status", "gateway_receipt_complete", "cucumber_selector", "scenario",
                  "feature", "gateway_receipt", "gateway_receipt_sha256")
        def scenarios(writer, paths):
            writer.writerow(labels)
            for path in paths:
                for name in json.loads(path.read_text())["cucumber"]["feature_sha256"]:
                    writer.writerow(("passed", "passed", "True", name + ":1", name, name, str(path), "a" * 64))
        with tempfile.TemporaryDirectory() as work, patch("journeys.observed", side_effect=scenarios):
            root = Path(work)
            common = dict.fromkeys(("host", "caller_requested", "source_commit", "packages", "jdk", "fixture_id",
                                    "engine", "db_image", "db_version", "jdk_image", "fixture_manifest_sha256",
                                    "observer_sha256", "qualification_sha256", "loaded", "tree_sha256",
                                    "database_memory_mib"), "same")
            def put(name, features, **kwargs):
                path = root / name
                path.write_text(json.dumps({**common, **kwargs, "cucumber": {"harness_commit": select_revision([], "HEAD"),
                    "features": ["all"] if name == "full" else features, "feature_sha256": dict.fromkeys(features, "checked")}}))
                return path
            ref, left, right = put("full", ["one", "two"]), put("left", ["one"]), put("right", ["two"])
            def verify(paths, gaps=False):
                out = io.StringIO()
                partitioned(csv.writer(out), paths, ref, report_gaps=gaps)
                return list(csv.DictReader(io.StringIO(out.getvalue())))
            self.assertEqual(len(verify([left, right])), 2)
            partial = verify([left], gaps=True)
            self.assertEqual([("one", "passed", str(left)), ("two", "unverified", "")],
                             [(r["scenario"], r["case_status"], r["target_receipt"]) for r in partial])
            with self.assertRaisesRegex(ValueError, "differ from the full reference"):
                verify([left])
            with self.assertRaisesRegex(ValueError, "repeated features"):
                verify([left, put("overlap", ["one", "two"])])
            with self.assertRaisesRegex(ValueError, "packages"):
                verify([left, put("wrong", ["two"], packages="changed")])
            with self.assertRaisesRegex(ValueError, "database topology"):
                verify([left, put("wrong-layout", ["two"], app_topology={"instances_per_role": 2, "db_topology": "primary"})])

    def test_scenario_inventory_reports_isolation_only_when_every_data_process_witnessed_it(self):
        connections = {f"{role}-{i}": {"observations": 1, "effective": "READ COMMITTED"} for role in ROLES for i in (1, 2)}
        receipt = {"app_topology": {"instances_per_role": 2, "db_topology": "primary-standby", "read_routing": "primary"},
                   "isolation": {"requested": "READ UNCOMMITTED", "workload_connections": connections}}
        self.assertEqual(dimensions(receipt), (2, "primary-standby", "primary", "READ UNCOMMITTED", "READ COMMITTED"))
        with patch.dict(connections["user-2"], {"effective": "SERIALIZABLE"}):
            self.assertIsNone(dimensions(receipt)[-1])
        del connections["user-2"]
        self.assertIsNone(dimensions(receipt)[-1])

    def test_gateway_with_a_direct_user_store_is_service_scoped(self):
        def entry(layer, owner, method):
            return {"layer": layer, "owner": owner, "method": method, "jar": "/app/jdbc.jar", "isolation": "2",
                    "threadName": "app-worker", "virtual": True}
        calls = [entry("store", "HibernateUserStore", "find")]
        calls.extend(entry("store", "HibernateMediaAssetStore", m) for m in ("find", "select", "persist"))
        calls.append(entry("driver", "PhysicalStatement", "execute"))
        def check(events):
            return repository_entries(events, "virtual", "jdbc.jar", "spring-jpa", "hibernate-session")
        self.assertEqual(check(calls)["api"], "hibernate-session")
        with self.assertRaisesRegex(ValueError, "unexpected persistence API"):
            check([*calls, entry("repository", "MediaAssetRepository", "save")])
        with self.assertRaisesRegex(ValueError, "missing user-service calls"):
            check([event for event in calls if event["method"] != "persist"])
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "receipt.json"
            path.write_text(json.dumps({"host": "spring-jpa", "engine": "postgresql", "caller_requested": "virtual",
                                        "user_service_api": "hibernate-session"}))
            with self.assertRaisesRegex(ValueError, "user service only"):
                gateway_receipts([path])
            self.assertFalse(next(iter(gateway_receipts([path], allow_user_scope=True).values()))[-1])

    def test_native_tweet_search_and_bookmarks_reject_the_wrong_api_and_repository_bypass(self):
        def event(owner, method, layer="store"):
            return {"owner": owner, "method": method, "layer": layer, "threadName": "tweet-worker",
                    "virtual": True, "jar": "/app/jdbc.jar", "isolation": "2"}
        stock = event("IndexedTweetCandidates", "findCandidates", "repository")
        events = [event("HibernateTweetAccess", name) for name in ("select", "nativeQuery", "persist")]
        events.extend(event("OrmTweetStore", m) for m in ("findLockedByIdAndUserId", "findByHashtag"))
        events.extend(event("OrmTweetRelations", m) for m in ("findByTextIn", "findRelationRowsByTweetIdIn"))
        events.extend((event("OrmIndexedCandidates", "findCandidates"), event("JdbcStatement", "execute", "driver")))
        def social(rows):
            return repository_entries(rows, "virtual", "jdbc.jar", "hibernate-session", role="tweet", engine="oracle")
        self.assertEqual(1, social(events)["caller_linked_driver_calls"])
        for bypass in (stock, event("EntityManagerTweetAccess", "nativeQuery")):
            with self.assertRaisesRegex(ValueError, "unexpected persistence API"):
                social([*events, bypass])
        with self.assertRaisesRegex(ValueError, "missing calls to OrmIndexedCandidates"):
            social([row for row in events if row["owner"] != "OrmIndexedCandidates"])
        with self.assertRaisesRegex(ValueError, "caller mismatch"):
            social([*events, {**events[0], "virtual": False}])
        with self.assertRaisesRegex(ValueError, "missing calls"):
            repository_entries(events, "virtual", "jdbc.jar", "hibernate-session", role="tweet", scope="shelves")

    def test_native_interaction_cleanup_requires_scheduler_crud_and_a_physical_driver(self):
        def entry(owner, method, layer="store"):
            return {"owner": owner, "method": method, "layer": layer, "threadName": "scheduler",
                    "virtual": False, "jar": "/app/jdbc.jar", "isolation": "2"}
        calls = [entry("EntityManagerInteractionAccess", m) for m in ("select", "find", "remove")]
        calls.extend(entry("OrmInteractionStore", m) for m in ("findAll", "deleteAll", "existsById"))
        calls.extend((entry("OrmFollowStore", "findByStatus"), entry("PhysicalStatement", "execute", "driver")))
        def check(events):
            return repository_entries(events, "scheduler", "jdbc.jar", "entity-manager", role="interaction", scope="cleanup")
        self.assertEqual("entity-manager", check(calls)["api"])
        with self.assertRaisesRegex(ValueError, "unexpected persistence API"):
            check([*calls, entry("LikeRepository", "deleteAll", "repository")])
        with self.assertRaisesRegex(ValueError, "did not record a statement"):
            check([row for row in calls if row["layer"] != "driver"])

    def test_native_user_and_media_trace_rejects_a_repository_bypass_and_missing_write(self):
        def entry(layer, owner, method):
            return {"layer": layer, "owner": owner, "method": method, "jar": "fixture.jar", "isolation": "2",
                    "threadName": "qualification-entity-manager-virtual", "virtual": True}
        calls = [entry("store", "OrmMediaAssetStore", name) for name in MEDIA_METHODS]
        for owner, names in (("EntityManagerUserStore", ("find", "select", "persist", "merge", "remove")),
                             ("EntityManagerMediaAssetStore", ("find", "select", "persist", "merge", "deleteIds"))):
            calls.extend(entry("store", owner, name) for name in names)
        calls.append(entry("driver", "org.postgresql.jdbc.PgPreparedStatement", "executeQuery"))
        def check(events):
            return caller_entries(events, "postgresql", "entity-manager", "virtual")
        self.assertTrue(check(calls)["virtual"])
        with self.assertRaisesRegex(ValueError, "MediaAssetRepository"):
            check([*calls, entry("repository", "MediaAssetRepository", "save")])
        with self.assertRaisesRegex(ValueError, "deleteIds"):
            check([event for event in calls if event["method"] != "deleteIds"])
        with self.assertRaisesRegex(ValueError, "requested caller"):
            check([*calls[:-1], {**calls[-1], "virtual": False}])

    def test_scenario_inventory_preserves_a_failed_case_and_checks_the_real_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "cucumber"
            (output / "failsafe-reports").mkdir(parents=True)
            report = output / "cucumber-report.json"
            cases = [{"type": "scenario", "name": name, "line": line, "steps": [{"result": {"status": status}}]}
                     for line, name, status in ((3, "read", "passed"), (8, "write", "failed"))]
            report.write_text(json.dumps([{"uri": "classpath:features/tweets.feature", "elements": cases}]))
            summary = output / "failsafe-reports/failsafe-summary.xml"
            summary.write_text("<summary><completed>2</completed><failures>1</failures><errors>0</errors><skipped>0</skipped></summary>")
            doc = {"engine": "postgresql", "host": "spring-r2dbc", "caller_requested": "reactive",
                   "source_commit": "a" * 40, "packages": dict.fromkeys(("gateway", *ROLES), "b" * 64),
                   "cucumber": {"completed": 2, "failures": 1, "errors": 0, "skipped": 0, "exit_code": 1,
                                "passed": False, "harness_commit": "c" * 40, "report_sha256": file_sha(report)}}
            receipt = root / "receipt.json"
            receipt.write_text(json.dumps(doc))
            buf = io.StringIO()
            observed_journeys(csv.writer(buf), [receipt])
            rows = list(csv.DictReader(io.StringIO(buf.getvalue())))
            self.assertEqual([r["scenario_status"] for r in rows], ["passed", "failed"])
            self.assertTrue(all(r["suite_status"] == "incomplete or failed" for r in rows))
            self.assertEqual(rows[1]["cucumber_selector"], "classpath:features/tweets.feature:8")
            self.assertEqual(rows[0]["gateway_receipt_sha256"], file_sha(receipt))
            report.write_text("[]")
            with self.assertRaisesRegex(ValueError, "report digest"):
                observed_journeys(csv.writer(io.StringIO()), [receipt])

    def test_cucumber_counts_each_requested_feature_and_observes_hook_failures(self):
        names = {"gateway/auth.feature": "a", "tweets/edit.feature": "b"}
        step = {"result": {"status": "passed"}}
        reports = [{"uri": "classpath:features/" + name,
                    "elements": [{"type": "scenario", "line": 7, "steps": [step], "after": [step]}]} for name in names]
        self.assertEqual(feature_results(reports, names), (dict.fromkeys(names, 1), True))
        with self.assertRaisesRegex(ValueError, "omitted selected"):
            feature_results(reports[:1], names)
        with self.assertRaisesRegex(ValueError, "unexpected or duplicate"):
            feature_results(reports + reports[:1], names)
        reports[1]["elements"][0]["after"] = [{"result": {"status": "failed"}}]
        self.assertFalse(feature_results(reports, names)[1])
        reports[0]["elements"] *= 2
        with self.assertRaisesRegex(ValueError, "repeated Cucumber scenario"):
            feature_results(reports, names)

    def test_gateway_evidence_matches_the_native_engine_caller_and_workload(self):
        digest = "a" * 64
        entry = {"owner": "UserRepository", "method": "findById", "threadName": "reactor-http-1",
                 "virtual": False, "calls": 1}
        libs = gateway_libraries("spring-r2dbc", "oracle")
        runtime = {k: {"jar_sha256": digest, "coordinate": coordinate, "class": cls,
                       "version": (PINS["shared"] if k == "provider" else PINS["drivers"]["oracle"])[coordinate]}
                   for k, (coordinate, cls) in libs.items()}
        receipt = {"host": "spring-r2dbc", "engine": "oracle", "caller_requested": "reactive", "source_commit": "b" * 40,
                   "oracle_tcps": {"application_logins": {role: {"tcps": 2} for role in ROLES}},
                   "journeys": {"user-summary": {"status": "passed"}}, "packages": dict.fromkeys(("gateway", *ROLES), digest),
                   "loaded": {r: {k: dict(v) for k, v in runtime.items()} for r in ROLES},
                   "jdk": dict.fromkeys(("gateway", *ROLES), PINS["jdk"]), "db_version": "Oracle test version",
                   "db_image": "oracle@sha256:" + digest, "tree_sha256": dict.fromkeys(("gateway", *ROLES), digest),
                   "caller_observations": {r: {"driver_calls": 1, "repository": [entry]} for r in ROLES}}
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "receipt.json"
            path.write_text(json.dumps(receipt))
            buf = io.StringIO()
            inventory(csv.writer(buf), [path])
            rows = list(csv.DictReader(io.StringIO(buf.getvalue())))
            passed = [r for r in rows if r["gateway_case_status"] == "passed"]
            self.assertEqual([(r["arm"], r["engine"], r["caller"], r["workload"]) for r in passed],
                             [("A", "oracle", "reactive", "throughput-user-summary")])
            self.assertEqual(passed[0]["gateway_source_commit"], receipt["source_commit"])
            self.assertEqual(passed[0]["gateway_db_image"], receipt["db_image"])
            self.assertEqual(json.loads(passed[0]["gateway_observed_oracle_logins"]), receipt["oracle_tcps"]["application_logins"])
            self.assertEqual(json.loads(passed[0]["gateway_loaded"]), receipt["loaded"])
            self.assertEqual(json.loads(passed[0]["gateway_jdk"])["tweet"], PINS["jdk"])
            self.assertTrue(any(r["gateway_case_status"] == "case absent" for r in rows))
            compact = io.StringIO()
            inventory(csv.writer(compact), [path], recorded_only=True)
            self.assertEqual(list(csv.DictReader(io.StringIO(compact.getvalue()))),
                             [r for r in rows if r["gateway_receipt"]])
            with self.assertRaisesRegex(ValueError, "one gateway receipt"):
                gateway_receipts([path, path])
            for target, change in ((receipt["loaded"]["user"]["driver"], {"version": "0"}),
                                   (receipt["loaded"]["tweet"]["driver"], {"jar_sha256": "c" * 64}),
                                   (receipt["loaded"]["interaction"]["provider"], {"class": "another.Provider"}),
                                   (receipt["jdk"], {"gateway": {"runtime": "another JDK"}}),
                                   (receipt["tree_sha256"], {"user": ""}), (receipt, {"db_image": "database:latest"})):
                with patch.dict(target, change):
                    path.write_text(json.dumps(receipt))
                    self.assertFalse(gateway_receipts([path])[("spring-r2dbc", "oracle", "reactive")][-1])
            receipt.update(host="spring-jpa", caller_requested="virtual")
            path.write_text(json.dumps(receipt))
            self.assertFalse(gateway_receipts([path])[("spring-jpa", "oracle", "virtual")][-1])
            receipt.update(host="spring-r2dbc", caller_requested="reactive")
            del receipt["caller_observations"]["tweet"]
            path.write_text(json.dumps(receipt))
            self.assertFalse(gateway_receipts([path])[("spring-r2dbc", "oracle", "reactive")][-1])

    def test_replaying_a_stage_receipt_cannot_qualify_mutiny_or_another_engine(self):
        from register import SQL_DISPATCH, VERTX_CLIENTS
        from plan import observed_provider
        host = "hibernate-stage"
        coordinate, cls = VERTX_CLIENTS["postgresql"]
        provider = {"coordinate": "org.hibernate.reactive:hibernate-reactive-core",
                    "class": "org.hibernate.reactive.stage.impl.StageSessionImpl",
                    "version": PINS["shared"]["org.hibernate.reactive:hibernate-reactive-core"], "jar_sha256": "b" * 64}
        driver = {"class": cls, "coordinate": coordinate, "version": PINS["drivers"]["postgresql"][coordinate], "jar_sha256": "c" * 64}
        access = {"class": "ro.tweebyte.persistence.hibernate.HibernateProvider$StageSession", "calls": 3,
                  "threads": ["vert.x-eventloop-thread-0"]}
        client = {"coordinate": SQL_DISPATCH[0], "class": SQL_DISPATCH[1],
                  "version": PINS["shared"][SQL_DISPATCH[0]], "jar_sha256": "d" * 64}
        receipt = {"loaded": {r: {"provider": provider, "driver": driver, "sql_client": client.copy()} for r in ROLES},
                   "caller_observations": {r: {"sql_provider": access} for r in ROLES}}
        self.assertTrue(observed_provider(receipt, host, "postgresql"))
        self.assertFalse(observed_provider(receipt, "hibernate-mutiny", "postgresql"))
        self.assertFalse(observed_provider(receipt, host, "oracle"))
        with patch.dict(receipt["loaded"]["user"], {"sql_client": {}}):
            self.assertFalse(observed_provider(receipt, host, "postgresql"))
        for change in ({"version": "5.1.8"}, {"jar_sha256": "e" * 64}):
            with patch.dict(receipt["loaded"]["user"]["sql_client"], change):
                self.assertFalse(observed_provider(receipt, host, "postgresql"))
        del receipt["caller_observations"]["tweet"]
        self.assertFalse(observed_provider(receipt, host, "postgresql"))

    def test_bookmark_http_evidence_does_not_imply_a_mapped_entity_api(self):
        cards = [{"id": str(id), "content": "post"} for id in (1, 2, 3)]
        rows = [{"shelf": {"id": id, "parentId": parent, "ownerId": "owner", "revision": revision}, "cards": items}
                for id, parent, revision, items in (("root", None, 3, cards), ("child", "root", 1, [cards[1], cards[0]]), ("leaf", "child", 0, []))]
        record = {"collections": {
            "http": {"wrong_owner": 403, "anonymous": 401, "create": 201, "append": 200, "post_commit_read": 200,
                     "concurrent_edits": [200, 409], "forced_rollback": 500, "positive_control": 200},
            "independent": {"cards_after_failure": 1, "revision_after_failure": 2, "final_cards": 3, "final_revision": 3,
                            "concurrent_winner": "Two"},
            "bookmark_graph": {"tree_depths":[0,1,2], "expected_graph": rows, "catalog_pages_checked": 2, "duplicate_batch_status": 409}}}
        status, access = collection_outcome(record, "hibernate-stage", "collections-tree")
        self.assertEqual(status, "passed")
        self.assertIn("entity trace required", access)
        self.assertEqual(collection_outcome(record, "spring-jpa", "collections-tree")[1], "Jakarta EntityManager in the Spring service")
        trace = {"session": "org.hibernate.reactive.stage.impl.StageSessionImpl", "driver": "physical.jar",
                 "threads": ["vert.x-eventloop-thread-0"], "driver_calls": 3,
                 "store_operations": ["page", "one", "catalog", "tree", "create", "rename", "append"],
                 "methods": dict.fromkeys(["find", "fetch", "persist", "flush", "createSelectionQuery", "createMutationQuery"], 1)}
        record["loaded"] = {"tweet": {"driver": {"path": "lib/physical.jar"}}}
        record["collections"]["entity_trace"] = trace
        self.assertEqual(collection_outcome(record, "hibernate-stage", "collections-tree")[1], "mapped Hibernate session")
        trace["methods"]["createNativeQuery"] = 1
        self.assertIn("entity trace required", collection_outcome(record, "hibernate-stage", "collections-tree")[1])
        del trace["methods"]["createNativeQuery"]
        trace["driver"] = "unrelated.jar"
        self.assertIn("entity trace required", collection_outcome(record, "hibernate-stage", "collections-tree")[1])
        rows[1]["cards"].reverse()
        with self.assertRaisesRegex(ValueError, "gateway receipt"):
            quarkus_gateway_contract(record["collections"])
        self.assertNotEqual(collection_outcome(record, "hibernate-stage", "collections-tree")[0], "passed")
        rows[1]["cards"].reverse()
        quarkus_gateway_contract(record["collections"])
        record["collections"]["independent"]["cards_after_failure"] = 2
        with self.assertRaisesRegex(ValueError, "gateway receipt"):
            quarkus_gateway_contract(record["collections"])
        self.assertNotEqual(collection_outcome(record, "hibernate-stage", "collections-tree")[0], "passed")

    def test_source_index_includes_compiled_provider_and_search_profiles(self):
        output = io.StringIO()
        write_paths(csv.writer(output))
        rows = list(csv.DictReader(io.StringIO(output.getvalue())))
        sites = {(r["source_stack"], r["path"].split("/src/")[1].split("/")[0], r["call"]) for r in rows}
        self.assertTrue({("async", "phase-b", "candidates.findCandidates"),
                         ("reactive", "phase-b", "candidates.findCandidates"),
                         ("reactive", "micronaut", "shelves.roots"),
                         ("reactive", "hibernate", "fetch"), ("reactive", "hibernate", "persistAll"),
                         ("reactive", "hibernate", "flush"), ("collections", "shared", "@Transactional"),
                         ("reactive", "jooq", "queries.resultQuery"),
                         ("reactive", "main", "replyRepository.findInteractionsForTweets"),
                         ("async", "main", "database.claimRevision"), ("async", "main", "database.findForUpdate"),
                         ("async", "main", "replyRepository.findInteractionsForTweets"), ("async", "phase-b", "database.nativeQuery"),
                         ("async", "main", "repository::save"), ("async", "main", "followRepository::findAllFollowedIds"),
                         ("reactive", "main", "tweetRepository::save"), ("reactive", "main", "mediaAssetRepository::deleteAllById")} <= sites)
        self.assertFalse(any("/src/test/" in r["path"] for r in rows))

    def test_mapped_shelf_trace_rejects_forwarded_queries_and_wrong_native_apis(self):
        def event(layer, owner, method, jar=""):
            return dict(layer=layer, owner=owner, method=method, threadName="vert.x-eventloop-thread-0", jar=jar)
        app = "ro.tweebyte.tweetservice.collections.HibernateShelfStore"
        stock = "org.hibernate.reactive.stage.impl.StageSessionImpl"
        events = [event("store", app, m) for m in ("page", "one", "catalog", "tree", "create", "rename", "append")]
        events.extend(event("hibernate", stock, m) for m in ("find", "fetch", "persist", "flush", "createSelectionQuery", "createMutationQuery"))
        events.append(event("driver", "codec", "encode", "/lib/physical.jar"))
        self.assertEqual(mapped_collections(events, "hibernate-stage", "physical.jar")["driver_calls"], 1)
        with self.assertRaisesRegex(ValueError, "differs"):
            mapped_collections(events, "hibernate-mutiny", "physical.jar")
        with self.assertRaisesRegex(ValueError, "forwarded"):
            mapped_collections(events + [event("hibernate", stock, "createNativeQuery")], "hibernate-stage", "physical.jar")
        with self.assertRaisesRegex(ValueError, "no physical"):
            mapped_collections(events, "hibernate-stage", "another.jar")

    def test_direct_jooq_requires_the_store_dsl_transaction_and_physical_driver(self):
        events = [{"layer": "store", "owner": "ro.tweebyte.tweetservice.collections.DirectJooqShelfDatabase", "method": k}
                  for k in ("rows", "update", "transaction")]
        events += [{"layer": "jooq", "owner": "org.jooq.impl.DefaultDSLContext", "method": k}
                   for k in ("resultQuery", "query", "transactionPublisher")]
        events.append({"layer": "driver", "jar": "/bundle/lib/postgres.jar"})
        self.assertEqual(direct_jooq_collections(events, "postgres.jar")["driver_calls"], 1)
        with self.assertRaisesRegex(ValueError, "missing"):
            direct_jooq_collections(events, "different.jar")
        bypass = {"layer": "store", "owner": "ro.tweebyte.persistence.jooq.JooqStatement", "method": "execute"}
        with self.assertRaisesRegex(ValueError, "forwarded SQL"):
            direct_jooq_collections([*events, bypass], "postgres.jar")

    def test_shelf_request_requires_its_fetch_plan_and_a_physical_driver(self):
        store = {"layer": "store", "owner": "ro.tweebyte.tweetservice.collections.HibernateShelfStore", "method": "catalog"}
        select = {"layer": "hibernate", "owner": "org.hibernate.reactive.mutiny.impl.MutinySessionImpl",
                  "method": "createSelectionQuery", "threadName": "vert.x-eventloop-thread-0"}
        physical = {"layer": "driver", "jar": "/app/lib/physical.jar"}
        good = [store, select, select, physical]
        def verify(events):
            return check_fetch_trace(events, "hibernate-mutiny", "physical.jar", "catalog", 0, 2)
        self.assertEqual(verify(good)["methods"], {"createSelectionQuery": 2})
        for bad in (good + [select | {"method": "fetch"}], good + [select | {"method": "persist"}],
                    good + [store], good[:-1], [store, select, physical]):
            with self.subTest(events=bad), self.assertRaises(ValueError):
                verify(bad)

    def test_gateway_waits_for_a_published_loopback_port_and_reports_an_early_exit(self):
        bound = 'running [{"HostIp":"127.0.0.1","HostPort":"49152"}]'
        with patch("check_gateway_collections.docker", side_effect=["running null", bound]), \
                patch("check_gateway_collections.time.sleep") as pause:
            self.assertEqual("127.0.0.1:49152", host_port("fixture", 8200))
            pause.assert_called_once()
        with patch("check_gateway_collections.docker", return_value="exited null"):
            with self.assertRaisesRegex(ValueError, "exited before publishing port 8200"):
                host_port("fixture", 8200)

    def test_inventory_covers_workload_files_and_distinguishes_stream_behavior(self):
        rows = list(workloads())
        self.assertEqual(len(rows), len({row["id"] for row in rows}))
        live = {str(p.relative_to(ROOT)) for tool, ext in (("jmeter", "*.jmx"), ("k6", "script.js"))
                for p in (ROOT / "testing/performance" / tool / "workloads").glob("*/" + ext)}
        self.assertEqual(live | {"testing/collections/load.js"}, {row["entry"] for row in rows})
        self.assertTrue(all((ROOT / w["launcher"]).is_file() for w in rows))
        self.assertEqual({"W0-sse": "none", "W1-sse": "none", "W1-buffered": "none", "W2-sse": "read"},
                         {w["id"][3:]: w["access"] for w in rows if w["id"].startswith("ai-")})
        self.assertTrue(any("gateway_jwt" in f for f in gateways()))

    def test_inventory_excludes_jooq_adapter_and_repeats_both_jpa_callers(self):
        out = io.StringIO()
        inventory(csv.writer(out))
        data = list(csv.DictReader(io.StringIO(out.getvalue())))
        self.assertFalse(any(r["framework_api"] == "jOOQ SQL" and r["arm"] == "B" for r in data))
        target = json.loads((ROOT / "deployment/phase-b/target.example.json").read_text())
        for row in data:
            if row["framework_api"] == "jOOQ SQL" and row["engine"] in ("oracle", "sqlserver"):
                self.assertIn("edition", row["qualification"])
                self.assertFalse(row["gateway_case"])
        for engine in ("oracle", "sqlserver"):
            with self.assertRaisesRegex(ValueError, "Open Source Edition"):
                configure(engine, "jooq", "reactive", "A", 1, "primary", "primary", "READ COMMITTED", target)
        jooq_reads = {r["engine"] for r in data if r["framework_api"] == "jOOQ SQL" and r["arm"] == "A"
                      and r["gateway_case"] == "user-profile"}
        self.assertEqual(jooq_reads, {"postgresql", "mysql", "mariadb"})
        for api in ("Spring Data JPA", "Jakarta EntityManager", "Hibernate Session"):
            found = {(r["engine"], r["caller"], r["arm"]) for r in data if r["framework_api"] == api}
            self.assertEqual({(e, c, a) for e in ENGINES for c in ("platform", "virtual") for a in "ABC"}, found)

    def test_session_isolation_and_replica_controls_are_independent(self):
        self.assertEqual("READ COMMITTED", isolation("postgresql", "READ UNCOMMITTED")["expected_effective"])
        with self.assertRaises(ValueError):
            isolation("oracle", "REPEATABLE READ")
        self.assertEqual("READ COMMITTED", isolation("sqlserver", "READ COMMITTED RCSI")["setting"])
        self.assertEqual("SNAPSHOT", isolation("sqlserver", "SNAPSHOT")["expected_effective"])
        target = json.loads((ROOT / "deployment/phase-b/target.example.json").read_text())
        plan = configure("postgresql", "spring-jpa", "virtual", "A", 2, "primary-standby", "primary", "READ COMMITTED", target)
        for key, amount in target["budget_per_role"].items():
            self.assertEqual(amount, 2 * plan["per_instance"][key])
        with self.assertRaises(ValueError):
            configure("postgresql", "spring-jpa", "virtual", "A", 1, "primary", "eligible", "READ COMMITTED", target)
        with self.assertRaises(ValueError):
            budgets({**target["budget_per_role"], "workers": 7}, 2)

    def test_native_target_uses_the_same_secure_settings_as_the_gateway_qualification(self):
        target = json.loads((ROOT / "deployment/phase-b/target.example.json").read_text())
        for engine in ENGINES:
            for host in ("hibernate-stage", "hibernate-mutiny"):
                if engine in ("mysql", "mariadb"):
                    for store in target["stores"].values():
                        store["primary"]["schema"] = store["primary"]["database"]
                plan = configure(engine, host, "reactive", "A", 2, "primary", "primary", "READ COMMITTED", target)
                config = runtime(plan, "tweet")
                self.assertEqual(config["spring.profiles.include"], host)
                self.assertEqual(config["tweebyte.database.schema"], target["stores"]["tweet"]["primary"]["schema"])
                self.assertEqual(config["spring.r2dbc.properties.sslMode"], "VERIFY_FULL")
                trust = "/etc/tweebyte/tls/" + ("oracle-wallet" if engine == "oracle" else "ca.crt")
                self.assertEqual(config["spring.r2dbc.properties.sslRootCert"], trust)
                self.assertNotIn("spring.profiles.include", runtime(plan, "gateway"))
                self.assertEqual(plan["per_instance"]["connections"], config["spring.r2dbc.pool.max-size"])
        target["native_tls"] = {"mode": "DISABLE"}
        plan = configure("oracle", "hibernate-stage", "reactive", "A", 1, "primary", "primary", "SERIALIZABLE", target)
        config = runtime(plan, "tweet")
        self.assertEqual((config["spring.r2dbc.properties.sslMode"], config["tweebyte.database.isolation"]),
                         ("DISABLE", "SERIALIZABLE"))
        target["native_tls"] = {"mode": "VERIFY_FULL", "trust_path": "../unmounted"}
        with self.assertRaisesRegex(ValueError, "absolute"):
            configure("oracle", "hibernate-stage", "reactive", "A", 1, "primary", "primary", "SERIALIZABLE", target)

    def test_postgres_migrations_and_stock_connections_verify_the_hostname(self):
        target = json.loads((ROOT / "deployment/phase-b/target.example.json").read_text())
        for host, caller in (("spring-jpa", "platform"), ("spring-r2dbc", "reactive"), ("jooq", "reactive")):
            plan = configure("postgresql", host, caller, "A", 1, "primary", "primary", "READ COMMITTED", target)
            settings = runtime(plan, "user")
            self.assertIn("sslmode=verify-full&sslrootcert=/etc/tweebyte/tls/ca.crt", settings["spring.flyway.url"])
            if host == "spring-jpa":
                self.assertEqual(settings["spring.datasource.hikari.data-source-properties.sslmode"], "verify-full")
            else:
                self.assertEqual(settings["spring.r2dbc.properties.sslMode"], "VERIFY_FULL")

    def test_oracle_migrations_and_workload_are_configured_for_the_same_listener(self):
        target = json.loads((ROOT / "deployment/phase-b/target.example.json").read_text())
        endpoint = target["stores"]["tweet"]["primary"]
        endpoint.update(host="ora.test", database="FREEPDB1", schema="TB_TWEET")
        for host, caller in (("spring-jpa", "virtual"), ("entity-manager", "platform"), ("hibernate-session", "virtual"),
                             ("spring-r2dbc", "reactive"), ("hibernate-stage", "reactive"), ("hibernate-mutiny", "reactive")):
            with self.subTest(host=host):
                plan = configure("oracle", host, caller, "A", 1, "primary", "primary", "READ COMMITTED", target)
                config = runtime(plan, "tweet")
                wallet = plan["native_tls"]["trust_path"]
                self.assertEqual(config["spring.flyway.url"], "jdbc:oracle:thin:@tcps://ora.test:2484/FREEPDB1"
                                 + "?ssl_server_dn_match=true&wallet_location=" + wallet)
                if caller != "reactive":
                    self.assertEqual(config["spring.datasource.url"], config["spring.flyway.url"])
                elif host == "spring-r2dbc":
                    self.assertEqual(config["spring.r2dbc.url"], "r2dbcs:oracle://ora.test:2484/FREEPDB1"
                                     + "?oracle.net.ssl_server_dn_match=true&oracle.net.wallet_location=" + wallet)
                else:
                    self.assertEqual(config["spring.r2dbc.url"], "r2dbc:oracle://ora.test:2484/FREEPDB1")
                    self.assertEqual(config["spring.r2dbc.properties.sslRootCert"], wallet)
                mounts = [v for v in service_tls(plan, "tweet", []) if v["target"] == wallet]
                self.assertEqual(len(mounts), 1)
                self.assertTrue(mounts[0]["read_only"])
                self.assertFalse(any(v["target"] == wallet for v in service_tls(plan, "gateway", [])))
        endpoint["port"] = 2944
        target["native_tls"] = {"mode": "VERIFY_CA", "trust_path": "/mounted/trust"}
        plan = configure("oracle", "hibernate-stage", "reactive", "A", 1, "primary", "primary", "SERIALIZABLE", target)
        config = runtime(plan, "tweet")
        self.assertIn(":2944/FREEPDB1?ssl_server_dn_match=false&wallet_location=/mounted/trust", config["spring.flyway.url"])
        self.assertEqual(config["spring.r2dbc.properties.sslMode"], "VERIFY_CA")
        del endpoint["port"]
        target["native_tls"] = {"mode": "DISABLE"}
        plan = configure("oracle", "spring-r2dbc", "reactive", "A", 1, "primary", "primary", "READ COMMITTED", target)
        config = runtime(plan, "tweet")
        self.assertEqual(config["spring.flyway.url"], "jdbc:oracle:thin:@//ora.test:1521/FREEPDB1")
        self.assertEqual(config["spring.r2dbc.url"], "r2dbc:oracle://ora.test:1521/FREEPDB1")

    def test_target_check_requires_active_identity_and_the_complete_fixture(self):
        with self.assertRaisesRegex(ValueError, "keycloak"):
            check_target({"services": {"frontend": {}}}, {}, {}, None)
        with tempfile.TemporaryDirectory() as work:
            directory = Path(work) / "fixture"
            generate("postgresql", "sample", 2, TOKEN, directory)
            self.assertEqual(verify_fixture(directory, "postgresql"), file_sha(directory / "manifest.json"))
            seed = directory / "tweet/seed.sql"
            seed.write_text(seed.read_text() + "\n")
            with self.assertRaisesRegex(ValueError, "digest mismatch for tweet/seed"):
                verify_fixture(directory, "postgresql")
            seed.unlink()
            with self.assertRaisesRegex(ValueError, "inventory"):
                verify_fixture(directory, "postgresql")

    def test_all_engines_have_deterministic_service_owned_fixtures(self):
        counts = None
        logical_seeds = set()
        for engine in ENGINES:
            with self.subTest(engine=engine), tempfile.TemporaryDirectory() as temp:
                d = Path(temp) / "fixture"
                a = generate(engine, "sample", 4, TOKEN, d)
                b = generate(engine, "sample", 4, TOKEN, Path(temp) / "copy")
                self.assertEqual(a, b)
                logical_seeds.add(a["logical_seed_sha256"])
                self.assertEqual(set(a["roles"]), {"user", "tweet", "interaction"})
                biography = d / "user/migration/V2__empty_profile_biography.sql"
                self.assertEqual(biography.is_file(), engine == "oracle")
                if engine == "oracle":
                    self.assertIn("biography NULL", biography.read_text())
                usernames = d / "user/migration/V2__case_sensitive_user_names.sql"
                self.assertEqual(usernames.exists(), engine == "sqlserver")
                if engine == "sqlserver":
                    self.assertIn("COLLATE Latin1_General_100_BIN2", usernames.read_text())
                    self.assertIn("UNIQUE (user_name)", usernames.read_text())
                owned = {k: v["tables"] for k, v in a["roles"].items()}
                if counts:
                    self.assertEqual(counts, owned)
                counts = owned
                self.assertEqual(9, len((d / "inputs/updates.csv").read_text().splitlines()))
                for role in owned:
                    reset = (d / role / "reset.sql").read_text().splitlines()
                    self.assertTrue(all(str(TOKEN) in line and f"service_role='{role}'" in line for line in reset))
                self.assertIn("000000000000", (d / "user/reset.sql").read_text().replace("-", ""))
        self.assertEqual(len(logical_seeds), 1)

    def test_trial_identity_distinguishes_changed_rows_with_the_same_fixture_id_and_counts(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            current = generate("sqlserver", "sample", 2, TOKEN, root / "new")
            with patch("fixture.SOCIAL_TWEET_STAMP", "2026-01-02 03:04:05"):
                tied = generate("sqlserver", "sample", 2, TOKEN, root / "tied")
            self.assertEqual(current["roles"], tied["roles"])
            self.assertNotEqual(fixture_identity(current, []), fixture_identity(tied, []))
            legacy = {key: tied[key] for key in ("fixture_id", "scale", "owners", "writers")}
            self.assertEqual(fixture_identity({**legacy, "format": 1}, []), canonical([*legacy.values(), []]))

    def test_trace_detects_raw_bypass_even_with_an_adapter_sibling(self):
        common = {"role": "tweet", "operation": "replace-mentions", "phase": "application", "trace": "r"}
        events = [{**common, "id": "request", "parent": None, "layer": "application"},
                  {**common, "id": "via", "parent": "request", "layer": "adapter", "component": "tested-api"},
                  {**common, "id": "sql", "parent": "via", "layer": "driver", "connection": "txn"}]
        adapter_trace(events, "tested-api", [("tweet", "replace-mentions")])
        raw = {**events[-1], "id": "raw", "parent": "request"}
        with self.assertRaisesRegex(ValueError, "bypassed"):
            adapter_trace([*events, raw], "tested-api", [("tweet", "replace-mentions")])
        for phase in ("setup", "verification"):
            independent = {**raw, "phase": phase, "parent": None, "trace": f"control-{phase}", "operation": "check-rows"}
            adapter_trace([*events, independent], "tested-api", [("tweet", "replace-mentions")])
            with self.assertRaisesRegex(ValueError, "shares an application trace"):
                adapter_trace([*events, {**raw, "phase": phase, "parent": None}], "tested-api", [("tweet", "replace-mentions")])
            with self.assertRaisesRegex(ValueError, "crossed"):
                adapter_trace([*events, {**independent, "parent": "request"}], "tested-api", [("tweet", "replace-mentions")])
        with self.assertRaisesRegex(ValueError, "unclassified"):
            adapter_trace([*events, {**raw, "phase": "unassigned"}], "tested-api", [("tweet", "replace-mentions")])
        with self.assertRaises(ValueError):
            adapter_trace(events, "tested-api", [("tweet", "bookmark")])
        with self.assertRaises(ValueError):
            same_bytes({"driver": "a" * 64}, {"driver": "b" * 64}, {"driver"})

    def test_xa_crash_requires_the_matching_prepared_branches_and_durable_decision(self):
        baseline = {role: {"rows": [], "prepared": []} for role in ("left", "right")}
        state = {role: {"rows": [], "prepared": ["131077_WA==_" + branch]} for role, branch in (("left", "QQ=="), ("right", "Qg=="))}
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            log = root / "writer.log"
            log.write_text("PREPARED 58 41\nPREPARED 58 42\nCRASH after-decision\n")
            with self.assertRaisesRegex(ValueError, "durable coordinator decision"):
                verify_crash("after-decision", baseline, state, log, root)
            store = root / "AtomicAction"
            store.mkdir()
            (store / "uid").write_bytes(b"synthetic durable record")
            self.assertIn("AtomicAction/uid", verify_crash("after-decision", baseline, state, log, root))
            with patch.dict(state["right"], {"prepared": ["131077_WQ==_Qg=="]}):
                with self.assertRaisesRegex(ValueError, "branches differ"):
                    verify_crash("after-decision", baseline, state, log, root)
            with patch.dict(state["left"], {"rows": ["after-decision:left"]}):
                with self.assertRaisesRegex(ValueError, "marker visibility"):
                    verify_crash("after-decision", baseline, state, log, root)

    def test_xa_recovery_requires_the_correct_server_and_full_xid_for_every_acknowledgement(self):
        state = {"left": {"prepared": []}, "right": {"prepared": ["131077_WA==_Qg=="]}}
        votes = "XA_VOTE left 131077 58 41\nXA_VOTE right 131077 58 42\n"
        with tempfile.TemporaryDirectory() as work:
            writer, recovery = (Path(work) / name for name in ("writer.log", "recovery.log"))
            writer.write_text(votes + "XA_COMMIT left 131077 58 41\n")
            correct = "XA_COMMIT right 131077 58 42\n"
            recovery.write_text(correct)
            confirm_named_writes("after-first-commit", writer, state, recovery)
            for bad in (correct.replace("right", "left"), correct.replace("131077", "1234"), correct * 2,
                        correct.replace("COMMIT", "ROLLBACK"), ""):
                recovery.write_text(bad)
                with self.assertRaises(ValueError):
                    confirm_named_writes("after-first-commit", writer, state, recovery)
            with patch.dict(state["right"], {"prepared": ["1234_WA==_Qg=="]}):
                with self.assertRaisesRegex(ValueError, "prepared XID"):
                    confirm_named_writes("after-first-commit", writer, state)

    def test_package_gate_rejects_missing_duplicate_and_wrong_runtime_jars(self):
        required_gateway = required("spring-jpa", "postgresql", "gateway")
        deps = []
        for ga in sorted(required_gateway):
            group, artifact = ga.split(":")
            deps.append(dict(groupId=group, artifactId=artifact, version=PINS["shared"][ga], scope="compile"))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tree = root / "tree.json"
            tree.write_text(json.dumps(dict(groupId="test", artifactId="gateway", version="1", children=deps)))
            def package(missing=False, extra=False, wrong=False):
                with ZipFile(root / "app.jar", "w") as app:
                    for i, n in enumerate(deps):
                        if missing and i == 0:
                            continue
                        ver = "0.0" if wrong and i == 0 else n["version"]
                        app.writestr(f"BOOT-INF/lib/{n['artifactId']}-{ver}.jar", n["artifactId"])
                        if extra and i == 0:
                            app.writestr(f"BOOT-INF/lib/{n['artifactId']}-0.1.jar", "other")
                return verify(root / "app.jar", tree, "spring-jpa", "postgresql", "gateway")
            self.assertEqual(required_gateway, set(package()["shared"]))
            for case in ("missing", "extra", "wrong"):
                with self.subTest(case=case), self.assertRaises(ValueError):
                    package(**{case: True})

    def test_repackaged_driver_reuses_the_name_and_requires_the_registered_bytes(self):
        original = "org.postgresql:r2dbc-postgresql"
        replacement = "example.vendor:r2dbc-postgresql"
        digest = "d" * 64
        versions = {**PINS["shared"], **PINS["drivers"]["postgresql"]}
        runtime = {ga: versions[ga] for ga in required("spring-jpa", "postgresql", "tweet")}
        second = "io.r2dbc:r2dbc-mssql"
        second_replacement = "example.vendor:r2dbc-mssql"
        runtime[replacement] = "2.0-test"
        runtime[second_replacement] = "3.0-test"
        libs = {f"BOOT-INF/lib/{ga.split(':')[1]}-{version}.jar": digest for ga, version in runtime.items()}
        patches = {original: {"coordinate": replacement, "version": "2.0-test", "sha256": digest,
                              "reason": "registered alternative transport"}}
        patches[second] = {"coordinate": second_replacement, "version": "3.0-test", "sha256": digest,
                           "reason": "one artifact runs with either driver"}
        from register import driver_differences
        self.assertEqual(driver_differences({"postgresql": {original: patches[original]}, "sqlserver": {second: patches[second]}}), patches)
        with self.assertRaisesRegex(ValueError, "unregistered"):
            driver_differences({"oracle": {second: patches[second]}})
        with tempfile.TemporaryDirectory() as work:
            tree = Path(work) / "runtime-tree.json"
            def check():
                nodes = [{"groupId": ga.split(":")[0], "artifactId": ga.split(":")[1], "version": version}
                         for ga, version in runtime.items()]
                tree.write_text(json.dumps({"groupId": "test", "artifactId": "app", "version": "1", "children": nodes}))
                return verify_contents(libs, {}, tree, "spring-jpa", "postgresql", "tweet", patches)
            self.assertEqual(check()["shared"][replacement]["sha256"], digest)
            self.assertEqual(check()["shared"][second_replacement]["sha256"], digest)
            stock = f"BOOT-INF/lib/r2dbc-postgresql-{versions[original]}.jar"
            libs[stock] = digest
            with self.assertRaisesRegex(ValueError, "one packaged library"):
                check()
            del libs[stock]
            runtime[original] = versions[original]
            with self.assertRaisesRegex(ValueError, "both stock and replacement"):
                check()
            del runtime[original]
            libs["BOOT-INF/lib/r2dbc-postgresql-2.0-test.jar"] = "a" * 64
            with self.assertRaisesRegex(ValueError, "differs from the frozen"):
                check()

    def test_binary_context_preserves_libraries_and_rejects_changes_outside_the_app_jar(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            folder = root / "gateway"
            lib = folder / "lib"
            lib.mkdir(parents=True)
            deps = []
            for coordinate in sorted(required("spring-r2dbc", "postgresql", "gateway")):
                group, artifact = coordinate.split(":")
                version = PINS["shared"][coordinate]
                deps.append({"groupId": group, "artifactId": artifact, "version": version, "scope": "compile"})
                (lib / f"{artifact}-{version}.jar").write_bytes(coordinate.encode())
            (folder / "runtime-tree.json").write_text(json.dumps({"groupId": "test", "artifactId": "gateway", "version": "1", "children": deps}))
            (folder / "app.jar").write_bytes(b"fixture")
            (folder / "start").write_bytes(b"#!/bin/sh\nexit 0\n")
            register = verify(folder, folder / "runtime-tree.json", "spring-r2dbc", "postgresql", "gateway")
            receipt = {"packages": {"gateway": register["packages"]["app.jar"]}, "tree_sha256": {"gateway": register["tree_sha256"]}}
            def pack(name):
                return pack_role(root / name, b"fixture", folder, "spring-r2dbc", "postgresql", "gateway", receipt, register)
            self.assertEqual(pack("first.tar")["context_sha256"], pack("second.tar")["context_sha256"])
            next(lib.iterdir()).write_bytes(b"changed provider")
            with self.assertRaisesRegex(ValueError, "differs from the gateway"):
                pack("changed.tar")
            (folder / "outside.txt").touch()
            with self.assertRaisesRegex(ValueError, "unexpected bundle contents"):
                pack("extra.tar")

    def test_oci_tag_distinguishes_identical_packages_with_different_source_labels(self):
        context = "a" * 64
        revision = "b" * 40
        self.assertEqual("2f4ce7270f332276802bb030a1cd8f4edd1fea4bab4d75d50f7abd67df82888b",
                         portable_tag(context, revision))
        self.assertNotEqual(portable_tag(context, revision), portable_tag(context, "c" * 40))
        self.assertNotEqual(portable_tag(context, revision), portable_tag("d" * 64, revision))
        with self.assertRaisesRegex(ValueError, "full context digest and source revision"):
            portable_tag(context, revision[:12])

    def test_oci_import_rejects_changed_archive_before_running_docker(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            register = root / "oci-images.json"
            rows = {r: {"archive": r + ".oci.tar", "archive_sha256": "0"*64} for r in ("gateway", *ROLES)}
            register.write_text(json.dumps({"roles": rows, "format": 1}))
            (root / "gateway.oci.tar").write_bytes(b"changed")
            with patch("import_images.subprocess.check_output") as docker:
                with self.assertRaisesRegex(ValueError, "register differs"):
                    import_images(register, "0"*64)
                with self.assertRaisesRegex(ValueError, "archive checksum"):
                    import_images(register, file_sha(register))
                docker.assert_not_called()

    def test_repository_entry_checks_actual_caller_and_application_driver(self):
        repository = {"layer": "repository", "owner": "TweetRepository", "method": "findById",
                      "threadName": "io-1", "virtual": True}
        driver = {"layer": "driver", "jar": "jar:nested:/app/service.jar/!BOOT-INF/lib/sample-driver.jar!/",
                  "threadName": "io-1", "isolation": "READ_COMMITTED"}
        events = [repository, driver]
        self.assertEqual(1, repository_entries(events, "virtual", "sample-driver.jar")["driver_calls"])
        with self.assertRaisesRegex(ValueError, "caller mismatch"):
            repository_entries(events, "platform", "sample-driver.jar")
        with self.assertRaisesRegex(ValueError, "did not record a statement"):
            repository_entries(events, "virtual", "another-driver.jar")
        with self.assertRaisesRegex(ValueError, "no observed repository"):
            repository_entries([driver], "virtual", "sample-driver.jar")
        session = {"layer": "store", "owner": "ro.tweebyte.persistence.hibernate.HibernateProvider$StageSession",
                   "method": "execute", "threadName": "vert.x-eventloop-thread-1"}
        with self.assertRaisesRegex(ValueError, "no SQL call entered"):
            repository_entries([*events, session], "reactive", "sample-driver.jar", "hibernate-mutiny")
        proof = repository_entries([*events, session], "reactive", "sample-driver.jar", "hibernate-stage")
        self.assertEqual(1, proof["sql_provider"]["calls"])

    def test_quarkus_platform_rejects_another_platform_or_mixed_api(self):
        platform = "4.0.1"
        pins = QUARKUS_PLATFORMS[platform]
        coordinates = required("quarkus-orm", "oracle", "tweet")
        with tempfile.TemporaryDirectory() as temp:
            tree = Path(temp) / "runtime-tree.json"
            libs, deps = {}, []
            for coordinate in sorted(coordinates):
                group, artifact = coordinate.split(":")
                version = pins[coordinate]
                deps.append(dict(groupId=group, artifactId=artifact, version=version, scope="runtime"))
                libs[f"lib/main/{group}.{artifact}-{version}.jar"] = "a" * 64
            tree.write_text(json.dumps(dict(groupId="test", artifactId="collections", version="1", children=deps)))
            def register(selected):
                return verify_contents(libs, {}, tree, "quarkus-orm", "oracle", "tweet", quarkus_platform=selected)
            self.assertEqual(register(platform)["shared"]["com.oracle.database.jdbc:ojdbc11"]["version"], "23.26.3.0.0")
            libs["lib/main/io.vertx.vertx-sql-client-codec-5.1.8.jar"] = "b" * 64
            with self.assertRaisesRegex(ValueError, "vertx-sql-client-codec expected 5.2.3"):
                register(platform)
            del libs["lib/main/io.vertx.vertx-sql-client-codec-5.1.8.jar"]
            with self.assertRaisesRegex(ValueError, "expected"):
                register("3.40.2")
            libs["lib/main/jakarta.persistence.jakarta.persistence-api-3.2.0.jar"] = "b" * 64
            with self.assertRaisesRegex(ValueError, "one packaged library"):
                register(platform)

    def test_quarkus_requires_the_same_engine_and_shared_client_that_the_jvm_loaded(self):
        from register import VERTX_CLIENTS
        coord, cls = VERTX_CLIENTS["postgresql"]
        common = "lib/main/io.vertx.vertx-sql-client-5.2.3.jar"
        driver = "lib/main/io.vertx.vertx-pg-client-5.2.3.jar"
        jars = {common: "c" * 64, driver: "d" * 64}
        log_lines = [f"[class,load] io.vertx.sqlclient.SqlClient source: file:/bundle/{common}",
                     f"[class,load] {cls} source: file:/bundle/{driver}"]
        with tempfile.TemporaryDirectory() as temp:
            log = Path(temp) / "classes.log"
            log.write_text("\n".join(log_lines))
            seen = loaded_clients(log, jars, "postgresql")
            self.assertEqual((seen[coord]["sha256"], seen["io.vertx:vertx-sql-client"]["version"]), ("d" * 64, "5.2.3"))
            with self.assertRaisesRegex(ValueError, "requires one loaded source"):
                loaded_clients(log, jars, "oracle")
            log.write_text("\n".join([*log_lines, log_lines[0].replace("5.2.3", "5.1.8")]))
            with self.assertRaisesRegex(ValueError, "requires one loaded source"):
                loaded_clients(log, jars, "postgresql")

    def test_admission_rejects_a_mismatched_runtime_sql_client_at_resume(self):
        expected = gateway_libraries("hibernate-stage", "postgresql")
        runtime = {"role": "user", "engine": "postgresql", "jdk": PINS["jdk"], "loaded": {}}
        package = {"shared": {}, "libraries": {}}
        for index, (kind, (coord, cls)) in enumerate(expected.items(), 1):
            sha = str(index) * 64
            version = (PINS["drivers"]["postgresql"] if kind == "driver" else PINS["shared"])[coord]
            runtime["loaded"][kind] = {"class": cls, "coordinate": coord, "version": version, "jar_sha256": sha}
            package["libraries"][kind + ".jar"] = sha
            package["shared"][coord] = {"sha256": sha, "version": version}
        plan = {"host": "hibernate-stage", "engine": "postgresql"}
        for change in ({"version": "5.1.8"}, {"class": "other.Client"}, {"jar_sha256": "f" * 64}):
            with patch.dict(runtime["loaded"]["sql_client"], change), self.assertRaisesRegex(ValueError, "loaded io.vertx:vertx-sql-client"):
                observe_profile(plan, "user", runtime, package)
        del runtime["loaded"]["sql_client"]
        with self.assertRaisesRegex(ValueError, "loaded io.vertx:vertx-sql-client"):
            observe_profile(plan, "user", runtime, package)

    def test_generated_launchers_use_gateway_paths_and_owner_credentials(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            fixture = root / "fixture"
            generate("postgresql", "sample", 4, TOKEN, fixture)
            target = root / "launchers"
            prepare(fixture, target, "https://[::1]:8443", True, True)
            self.assertEqual(len(list(workloads())), len(list(target.glob("*/workload.json"))))
            for row in workloads():
                work = target / row["id"]
                cfg = json.loads((work / "workload.json").read_text())
                self.assertTrue(cfg["request_base"].startswith("https://[::1]:8443/"))
                if row["tool"] == "jmeter":
                    plan = ET.parse(work / "plan.jmx")
                    self.assertIn("-l", cfg["launcher"])
                    self.assertTrue(all(c.get("enabled") == "false" for c in plan.iter("ResultCollector")))
                    for sampler in plan.iter("HTTPSamplerProxy"):
                        path = sampler.find("stringProp[@name='HTTPSampler.path']").text
                        self.assertTrue(path.startswith("/" + cfg["role"] + "-service/"))
                    headers = [p.text for p in plan.iter("stringProp") if p.get("name") == "Header.value"]
                    auth = next(h for h in headers if h and "gateway_token" in h)
                    if "gateway_token_owner" in cfg:
                        self.assertIn(cfg["gateway_token_owner"], auth)
                else:
                    self.assertEqual(cfg["request_base"], cfg["environment"]["BASE_URL"])
            with self.assertRaisesRegex(ValueError, "only be sent to the gateway"):
                prepare(fixture, root / "invalid", "http://localhost", False, True)

    def test_driver_bundle_moves_without_the_checkout_inputs_and_rejects_modified_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fixture = root / "original fixture"
            generate("mariadb", "sample", 4, TOKEN, fixture)
            target = root / "generated"
            prepare(fixture, target, "https://gateway.example.invalid:8443", True, True)
            fixture.rename(root / "detached fixture")
            moved = target.rename(root / "other host")
            index, cases = verified_cases(moved)
            self.assertEqual(index["engine"], "mariadb")
            self.assertEqual(len(cases), 21)
            for name in ("http-fanout-get-tweet", "cacheread-following"):
                cfg = cases[name]
                env = cfg["environment"]
                keys = (moved / name / env["KEYS_FILE"]).read_text().splitlines()
                self.assertEqual(len(keys), int(env["TOTAL_KEYS"]))
                self.assertLess(int(env["HOT_COUNT"]), len(keys))
                self.assertEqual(cfg["entry_sha256"], file_sha(moved / name / "script.js"))
            for name in index["cases"]:
                self.assertNotIn(str(root), (moved / name / "workload.json").read_text())
            keys = moved / "inputs/follow-cohort.csv"
            keys.write_text(keys.read_text() + "unseeded-writer\n")
            with self.assertRaisesRegex(ValueError, "digest mismatch for ../inputs/follow-cohort"):
                verified_cases(moved)
            with self.assertRaisesRegex(ValueError, "cached digest mismatch"):
                artifact(keys, "unused", "sha256", "0" * 64, False)

    def test_two_instances_use_same_images_and_total_resources_on_both_hosts(self):
        target = json.loads((ROOT / "deployment/phase-b/target.example.json").read_text())
        plan = configure("postgresql", "spring-jpa", "platform", "A", 2, "primary-standby", "primary", "READ COMMITTED", target)
        roles = ("gateway", "user", "tweet", "interaction")
        images = {k: k + "@sha256:" + "a" * 64 for k in (*roles, "router", "frontend")}
        identity = ("keycloak", "keycloak-db")
        images["infrastructure"] = {name: name + "@sha256:" + "b" * 64 for name in identity}
        base = {"services": {"frontend": {}, **{name: {"profiles": ["full"]} for name in identity},
                             **{r + "-service": {"user": "spring"} for r in roles}}}
        base["services"]["tweet-service"]["environment"] = ["REUSED=one=two", "INHERITED", "SPRING_APPLICATION_JSON={\"existing\":true}"]
        base["services"]["keycloak"]["volumes"] = [
            {"type": "volume", "volume": {}, "source": "${TLS_DIR:-./certs}", "target": "/tls", "read_only": True},
            {"type": "volume", "source": "data", "target": "/data"}]
        with tempfile.TemporaryDirectory() as folder:
            fixture = Path(folder) / "fixture"
            generate("postgresql", "sample", 4, TOKEN, fixture)
            model = render(base, plan, images, fixture, "127.0.0.1")
            for name in identity:
                self.assertNotIn("profiles", model["services"][name])
            self.assertEqual("service_healthy", model["services"]["keycloak"]["depends_on"]["keycloak-db"]["condition"])
            for role in roles:
                svc = model["services"][role + "-instances"]
                self.assertEqual("${TWEEBYTE_SERVICE_USER:-65532:65532}", svc["user"])
                credentials = [mount for mount in svc["volumes"] if mount["target"].startswith("/etc/tweebyte/tls")]
                self.assertEqual({role + "-service.p12", "ca.crt", "truststore.p12"},
                                 {Path(m["target"]).name for m in credentials})
                self.assertTrue(all(m["read_only"] and not m["bind"]["create_host_path"] for m in credentials))
                self.assertIn("application-router", svc["depends_on"])
                if role in ("gateway", "user"):
                    self.assertEqual("service_healthy", svc["depends_on"]["keycloak"]["condition"])
                self.assertEqual((2, images[role]), (svc["deploy"]["replicas"], svc["image"]))
                self.assertEqual(plan["aggregate_budget_per_role"]["millicpu"], 2000 * svc["cpus"])
            self.assertIn("tweet-instances:9092", model["configs"]["application-routing"]["content"])
            effective = model["services"]["tweet-instances"]["environment"]
            self.assertEqual(effective["REUSED"], "one=two")
            self.assertIsNone(effective["INHERITED"])
            self.assertTrue(json.loads(effective["SPRING_APPLICATION_JSON"])["existing"])
            self.assertEqual(model["services"]["keycloak"]["volumes"], [
                {"type": "bind", "source": "${TLS_DIR:-./certs}", "target": "/tls", "read_only": True},
                {"type": "volume", "source": "data", "target": "/data"}])
            for api in ("entity-manager", "hibernate-session"):
                for caller in ("platform", "virtual"):
                    direct = configure("postgresql", api, caller, "A", 2, "primary-standby", "primary", "READ COMMITTED", target)
                    installed = render(base, direct, images, fixture, "127.0.0.1")
                    for role in ROLES:
                        service = installed["services"][role + "-instances"]
                        config = json.loads(service["environment"]["SPRING_APPLICATION_JSON"])
                        self.assertEqual(service["image"], images[role])
                        self.assertEqual(config["tweebyte.persistence.api"], api)
                        self.assertEqual(config["spring.threads.virtual.enabled"], caller == "virtual")
            plan["read_routing"] = "eligible"
            with self.assertRaisesRegex(ValueError, "remote_apply"):
                render(base, plan, images, fixture, "127.0.0.1")
            plan["postgresql_replication_ack"] = "remote_apply"
            model = render(base, plan, images, fixture, "127.0.0.1")
            for role in ROLES:
                service = model["services"][role + "-instances"]
                settings = json.loads(service["environment"]["SPRING_APPLICATION_JSON"])
                self.assertIn("db-standby.example.test", settings["tweebyte.routing.reader-url"])
                self.assertIn("sslmode=verify-full", settings["tweebyte.routing.reader-url"])
                self.assertIn("targetServerType=primary", settings["tweebyte.routing.primary-url"])
                self.assertIn("synchronous_commit%3Dremote_apply", settings["tweebyte.routing.primary-url"])
                self.assertEqual(settings["spring.main.sources"], "file:" + service["configs"][0]["target"])
                self.assertEqual(settings["tweebyte.routing.writer-connections"] + settings["tweebyte.routing.reader-connections"],
                                 plan["per_instance"]["connections"])
            plan["read_routing"] = "primary"
            control = render(base, plan, images, fixture, "127.0.0.1")
            for role in ROLES:
                env = control["services"][role + "-instances"]["environment"]
                settings = json.loads(env["SPRING_APPLICATION_JSON"])
                self.assertEqual(settings["tweebyte.routing.primary-url"], settings["tweebyte.routing.reader-url"])
                self.assertIs(settings["tweebyte.routing.reader-in-recovery"], False)
            plan["read_routing"] = "eligible"
            plan["isolation"]["setting"] = "SERIALIZABLE"
            with self.assertRaisesRegex(ValueError, "SERIALIZABLE"):
                render(base, plan, images, fixture, "127.0.0.1")
            plan["host"] = "spring-r2dbc"
            with self.assertRaisesRegex(ValueError, "routing"):
                render(base, plan, images, fixture, "127.0.0.1")

    def test_session_witness_distinguishes_sqlserver_and_aliases(self):
        self.assertEqual("READ COMMITTED", effective_isolation("postgresql", {"raw_isolation": "read uncommitted"}))
        self.assertEqual("READ COMMITTED RCSI", effective_isolation("sqlserver", {"raw_isolation": 2, "is_read_committed_snapshot_on": True}))
        self.assertEqual("SERIALIZABLE", effective_isolation("oracle", {"raw_isolation": "8", "isolation_source": "jdbc"}))
        with self.assertRaises(ValueError):
            effective_isolation("sqlserver", {"raw_isolation": 5, "snapshot_isolation_state": 0})
        with self.assertRaises(ValueError):
            effective_isolation("sqlserver", {"raw_isolation": 2})

    def test_estimate_requires_matching_pilot_durations(self):
        with self.assertRaisesRegex(ValueError, "missing"):
            estimate([{"case_id": "real", "trials": "3"}], [{"case_id": "different", "wall_seconds": "20"}])
        self.assertEqual((3, 60), estimate([{"case_id": "real", "trials": "3"}], [{"case_id": "real", "wall_seconds": "20"}]))

"""Run the repository's Cucumber suite on the disposable packaged gateway after the other checks finish."""
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
from xml.etree import ElementTree

from catalog import BLOCKING, ROOT, ROLES
from check_gateway_collections import mount
from check_users import JDK
from register import file_sha


MODULE = "testing/functional-equivalence"


def select_revision(features, revision):
    if features is None:
        if revision is not None:
            raise ValueError("--cucumber-revision requires --cucumber")
        return None
    result = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--verify", "--quiet", "--end-of-options",
                             (revision or "HEAD") + "^{commit}"], text=True, capture_output=True)
    if result.returncode:
        raise ValueError(f"unknown Cucumber harness revision: {revision or 'HEAD'}")
    return result.stdout.strip()


def source_tree(revision):
    return subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "--verify", "--end-of-options",
                                    revision + ":" + MODULE], text=True).strip()


def feature_results(groups, selected):
    observed = {}
    all_steps_passed = True
    for group in groups:
        uri = group["uri"].removeprefix("classpath:features/")
        if uri in observed or uri not in selected:
            raise ValueError(f"unexpected or duplicate Cucumber feature in the report: {uri}")
        scenarios = [element for element in group.get("elements", []) if element["type"] == "scenario"]
        locations = {scenario["line"] for scenario in scenarios}
        if not scenarios or len(locations) != len(scenarios):
            raise ValueError(f"empty or repeated Cucumber scenario in {uri}")
        for element in group["elements"]:
            for step in (*element.get("before", []), *element.get("steps", []), *element.get("after", [])):
                if step.get("result", {}).get("status") != "passed":
                    all_steps_passed = False
        observed[uri] = len(scenarios)
    if missing := sorted(selected.keys() - observed.keys()):
        raise ValueError(f"Cucumber report omitted selected features: {', '.join(missing)}")
    return observed, all_steps_passed


def wait_for_fixture(runner, primary, cidfile):
    while True:
        try:
            runner.wait(timeout=5)
            return None
        except subprocess.TimeoutExpired:
            pass
        inspected = subprocess.run(["docker", "inspect", "-f", "{{json .State}}", primary], capture_output=True, text=True)
        if inspected.returncode:
            continue
        state = json.loads(inspected.stdout)
        if state["Status"] not in ("exited", "dead"):
            continue
        try:
            cid = cidfile.read_text().strip()
        except FileNotFoundError:
            continue
        if not re.fullmatch(r"[a-f0-9]{64}", cid):
            continue
        # Docker wrote this ID for this run. Other suites can share this host.
        stopped = subprocess.run(["docker", "stop", "--timeout", "3", cid], capture_output=True)
        if stopped.returncode and runner.poll() is None:
            continue
        runner.wait()
        return {key: state[key] for key in ("Status", "ExitCode", "OOMKilled")}


def check(edge, fixture, engine, host, connections, features, out, media_cache_urls, revision, primary):
    out.mkdir()
    module = MODULE
    snapshot = fixture.parent / "cucumber-source"
    archive = subprocess.check_output(["git", "-C", str(ROOT), "archive", revision, module])
    with tarfile.open(fileobj=io.BytesIO(archive)) as source:
        source.extractall(snapshot, filter="data")
    (snapshot / module / "target").mkdir()
    (snapshot / "deployment/docker-compose/tls").mkdir(parents=True)
    feature_root = (snapshot / module / "src/test/resources/features").resolve()
    names = features or sorted(p.relative_to(feature_root).as_posix() for p in feature_root.rglob("*.feature"))
    selected = {}
    for name in names:
        path = (feature_root / name).resolve()
        if not path.is_relative_to(feature_root) or path.suffix != ".feature" or not path.is_file():
            raise ValueError(f"unknown Cucumber feature: {name}")
        relative = path.relative_to(feature_root).as_posix()
        if relative in selected:
            raise ValueError(f"duplicate Cucumber feature: {relative}")
        selected[relative] = file_sha(path)
    env = {"TWEEBYTE_FE_ENGINE": engine, "TWEEBYTE_FE_FIXTURE": "/fixture",
           "TWEEBYTE_FE_MEDIA_CACHE_URLS": ",".join(media_cache_urls),
           "TWEEBYTE_FE_KEYCLOAK_URL": "http://identity:8080", "TWEEBYTE_FE_KEYCLOAK_REALM": "tweebyte",
           "TWEEBYTE_FE_KEYCLOAK_ADMIN": "fixture-admin", "TWEEBYTE_FE_KEYCLOAK_PASSWORD": edge.admin_password,
           "TWEEBYTE_FE_REDIS_HOST": "redis", "TWEEBYTE_FE_REDIS_PORT": "6380", "TWEEBYTE_FE_REDIS_DB": "0",
           "TWEEBYTE_FE_REDIS_TLS": "true", "TWEEBYTE_FE_TLS_KEYSTORE_PASSWORD": edge.password,
           "TWEEBYTE_FE_TLS_TRUSTSTORE_PASSWORD": edge.password}
    for role, config in connections.items():
        prefix = "TWEEBYTE_FE_" + role.upper()
        env.update({prefix + "_JDBC_URL": config["spring.flyway.url"], prefix + "_USER": config["spring.flyway.user"],
                    prefix + "_PASSWORD": config["spring.flyway.password"]})
    stack = "async" if host in BLOCKING else {"spring-r2dbc": "reactive"}.get(host, host)
    gateway = "http://frontend" if edge.frontend else "https://gateway-service:8080"
    maven = ["./mvnw", "-B", "-ntp", "-P" + stack, "-DFE_REUSE_STACK=true",
             "-Dfe.gateway.base.url=" + gateway]
    maven.extend(f"-Dfe.{role}.health.url=https://{role}-service:{edge.ports[role]}/actuator/health" for role in ROLES)
    if features:
        maven.append("-Dcucumber.features=" + ",".join("classpath:features/" + name for name in selected))
    cache = Path(os.environ.get("TWEEBYTE_MAVEN_CACHE", ROOT / "testing-results/phase-b-preparation/m2"))
    cidfile = fixture.parent / "cucumber.cid"
    cmd = ["docker", "run", "--rm", "--cidfile", str(cidfile.resolve()), "--network", edge.network, "--cpus", "1", "--memory", "1536m",
           *mount(snapshot, "/checkout"), *mount(fixture, "/fixture"), *mount(edge.tls, "/etc/tweebyte/tls"),
           *mount(edge.tls, "/checkout/deployment/docker-compose/tls"),
           "--mount", f"type=bind,src={cache.resolve()},dst=/root/.m2",
           "--mount", f"type=bind,src={out.resolve()},dst=/checkout/{module}/target",
           "-w", "/checkout/" + module, "-e", "MAVEN_OPTS=-Xmx512m",
           *(arg for key in env for arg in ("-e", key)), JDK, *maven, "test-compile", "failsafe:integration-test", "failsafe:verify"]
    with (out / "functional.log").open("w") as log:
        with subprocess.Popen(cmd, env={**os.environ, **env}, stdout=log, stderr=subprocess.STDOUT) as result:
            db_exit = wait_for_fixture(result, primary, cidfile)
    receipt = {"harness_commit": revision, "harness_tree": source_tree(revision), "entry": module,
               "gateway_base_url": gateway, "media_cache_reset_urls": media_cache_urls,
               "features": list(selected) if features else ["all"],
               "feature_sha256": selected, "exit_code": result.returncode, "passed": False}
    if db_exit is not None:
        receipt["database_exit_during_suite"] = db_exit
    summary = out / "failsafe-reports/failsafe-summary.xml"
    report = out / "cucumber-report.json"
    if summary.is_file() and report.is_file():
        root = ElementTree.parse(summary).getroot()
        receipt.update({key: int(root.findtext(key)) for key in ("completed", "errors", "failures", "skipped")})
        receipt["report_sha256"] = file_sha(report)
        try:
            counts, all_steps_passed = feature_results(json.loads(report.read_bytes()), selected)
        except (KeyError, ValueError) as err:
            receipt["report_error"] = str(err)
            return receipt
        receipt["scenarios_by_feature"] = counts
        receipt["scenarios"] = sum(counts.values())
        receipt["passed"] = (db_exit is None and result.returncode == 0 and all_steps_passed and receipt["scenarios"] > 0
                             and receipt["completed"] == receipt["scenarios"]
                             and not any(receipt[k] for k in ("errors", "failures", "skipped")))
    return receipt

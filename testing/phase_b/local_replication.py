"""Prepare a local replica schedule from an exported pilot. Never execute a trial."""
import argparse
from collections import Counter
from hashlib import sha256
import ipaddress
import json
from pathlib import Path
from uuid import uuid4
import re

from catalog import BLOCKING, ENGINES, ROLES, SOCIAL_HOSTS, has_social_target
from plan import budgets, configure

REMOTE = {"redis", "toxiproxy", "toxiproxy-config", "prometheus", "grafana", "alertmanager",
          "loki", "promtail", "jaeger", "sonarqube", "sonarqube-db"}
OPS = ("authenticated-profile-read", "conditional-tweet-edit")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def endpoint(plan, role, side):
    store = plan["stores"][role][side]
    addresses = [re.search(r"//([^/:;?]+):(\d+)[/;]", store[key]) for key in ("jdbc", "r2dbc")]
    require(all(addresses) and addresses[0].groups() == addresses[1].groups(), "database URL mismatch")
    return addresses[0].groups()


def validate(plan):
    site = plan["external_data"]
    require(has_social_target(plan["host"], plan["engine"]), "requires a qualified social gateway")
    require(plan["per_instance"] == budgets(plan["aggregate_budget_per_role"], plan["instances_per_role"]),
            "per-instance resource drift")
    nodes = [ipaddress.ip_address(site[k]) for k in ("app", "data", "load", "metrics")]
    require(len(set(nodes)) == 4 and all(x.version == 4 and not (x.is_loopback or x.is_unspecified
            or x.is_multicast or x.is_link_local) for x in nodes), "need four distinct LAN addresses")
    host = site["data_host"]
    require(re.fullmatch(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", host) and
            not host.lower().endswith((".localhost", ".docker.internal")), "use data PC DNS or IP")
    if re.fullmatch(r"[0-9.]+", host):
        require(host == site["data"], "wrong data IP")
    port = site["redis_port"]
    require(type(port) is int and 0 < port <= 65535, "invalid Redis port")
    ports = site["proxy_ports"]
    sides = {"primary", "standby"} if plan["database_topology"] == "primary-standby" else {"primary"}
    require(set(ports) == set(ROLES), "missing proxy mapping")
    for role in ROLES:
        require(set(plan["stores"][role]) == sides, "wrong database topology")
        for side in sides:
            value = ports[role][side]
            require(type(value) is int and 0 < value <= 65535 and value != port and
                    endpoint(plan, role, side) == (host, str(value)), "wrong DB proxy endpoint")
        if "standby" in sides:
            require(ports[role]["primary"] != ports[role]["standby"], "shared listener")


def environment(plan, role):
    site = plan["external_data"]
    env = {"CACHE_HOST": site["data_host"], "CACHE_PORT": str(site["redis_port"])}
    if role in ROLES:
        env["DB_HOST"], env["DB_PORT"] = endpoint(plan, role, "primary")
    return env


def check_external(model, plan):
    validate(plan)
    services = model["services"]
    require(not REMOTE.intersection(services), "local data or monitoring stack")
    for name, svc in services.items():
        require(svc.get("platform") == "linux/arm64", "non-native service " + name)
        require(not REMOTE.intersection(svc.get("depends_on", {})), "local dependency")
    for role in (*ROLES, "gateway"):
        env = services[role + "-instances"]["environment"]
        require(all(env.get(k) == v for k, v in environment(plan, role).items()), "external endpoint drift")
        settings = json.loads(env["SPRING_APPLICATION_JSON"])
        require(not any(k in env for k in ("SPRING_DATA_REDIS_URL", "SPRING_REDIS_URL")) and
                "spring.data.redis.url" not in settings, "Redis URL overrides the external host")
        from render import runtime
        require(all(settings.get(k) == v for k, v in runtime(plan, role).items()), "runtime drift")


def cases(cell):
    for count in (1, 2):
        yield count, "primary", "primary", None
        yield count, "primary-standby", "primary", None
        if cell["engine"] == "postgresql" and cell["host"] in BLOCKING:
            yield count, "primary-standby", "primary", "remote_apply"
        yield count, "primary-standby", "eligible", "remote_apply" if cell["engine"] == "postgresql" else None


def schedule(export, site, targets):
    require(export["site"] == "local" and export["profile"] == "january-local" and
            export["windows"] == [["warmup", 10], ["pilot", 60]], "wrong pilot")
    rows = export["trials"]
    require(len(rows) == 1296, "incomplete input register")
    rate = min(row["rate"] for row in rows)
    require(type(rate) is int and rate > 0, "invalid base rate")
    selected = [r for r in rows if r["rate"] == rate and r["workload"] in OPS]
    keys = ("engine", "host", "caller", "arm", "workload")
    expected = {(e, h, c, a, w) for e in ENGINES for h in (*SOCIAL_HOSTS, "micronaut", "quarkus-orm")
                if h != "jooq" or has_social_target(h, e)
                for c in (("platform", "virtual") if h in BLOCKING else ("reactive",))
                for a in ("AC" if h == "jooq" else "ABC") for w in OPS}
    groups = {}
    for row in selected:
        key = tuple(row[k] for k in keys)
        group = groups.setdefault(key, {})
        require(row["block"] not in group, "duplicate block")
        group[row["block"]] = row
    require(set(groups) == expected and all(len(g) == 3 for g in groups.values()), "unmatched subset")
    for (engine, host, caller, arm, workload), blocks in groups.items():
        control = groups[engine, host, caller, "A", workload]
        require(blocks.keys() == control.keys() and
                all(row["pair"] == control[k]["pair"] for k, row in blocks.items()), "arm block mismatch")
    plans, trials, positions = {}, [], set()
    for row in selected:
        pos = (row["block"], row["pair"], row["order"])
        require(row["block"] and row["pair"] and type(row["order"]) is int and row["order"] > 0
                and pos not in positions, "missing or reused position")
        positions.add(pos)
    for cell in selected:
        e, h, c, a, w = (cell[k] for k in keys)
        options = list(cases(cell))
        options.sort(key=lambda x: sha256(json.dumps([cell["block"], x]).encode()).digest())
        for position, (n, db, route, ack) in enumerate(options, 1):
            name = "/".join([e, h, c, a, str(n), db, route, ack or "default"])
            reason = ""
            if not has_social_target(h, e):
                reason = "Directory requires a social route" if h == "micronaut" else "Collections requires a social route"
            elif route == "eligible" and not (e == "postgresql" and h in BLOCKING):
                reason = "no qualified standby reader for this engine and API"
            elif name not in plans:
                config = dict(targets[e])
                require("postgresql_replication_ack" not in config, "schedule owns acknowledgement")
                if ack:
                    config["postgresql_replication_ack"] = ack
                plan = configure(e, h, c, a, n, db, route, "READ COMMITTED", config)
                plan["external_data"] = site
                validate(plan)
                plans[name] = plan
            condition = f"{a}/{n}/{db}/{route}/{ack or 'default'}"
            trials.append(dict(cell, target=name, topology_order=position, track="local-replication",
                               condition=condition, execution_order=(cell["order"]-1)*len(options)+position,
                               status="blocked", reason=reason or "awaiting live qualification and schedule review"))
    return dict(baseline_sha256=sha256(json.dumps(export, sort_keys=True).encode()).hexdigest(),
                site="local", track="local-replication", windows=export["windows"], trials=trials,
                summary=dict(Counter(t["reason"] for t in trials)), completed=0), plans


def prepare_windows(root, report, plans, fixtures, settings):
    """Only prepare load inputs. No hook, network, service start or generator execution."""
    import conditional_trial
    import read_trial
    from urllib.parse import urlsplit

    require(set(settings) == {"gateway", "key_count", "preallocated_vus", "max_vus", "timeout_seconds",
                              "drain_seconds", "contenders"}, "supply one shared load configuration")
    for index, row in enumerate(report["trials"]):
        if row["target"] not in plans:
            continue
        p = plans[row["target"]]
        require(urlsplit(settings["gateway"]).hostname == p["external_data"]["app"], "wrong gateway host")
        for phase, seconds in report["windows"]:
            args = argparse.Namespace(**settings, plan=root/row["target"]/"plan.json",
                                      fixture=fixtures/p["engine"], site="local", phase=phase,
                                      physical_id=str(uuid4()), retry_of=None, workload=row["workload"],
                                      block_id="replica|" + row["block"], pair_id="replica|" + row["pair"],
                                      order=row["execution_order"], condition_id=row["condition"],
                                      rate_per_second=row["rate"], seconds=seconds,
                                      out=root/"windows"/str(index)/phase)
            runner = read_trial if row["workload"] == OPS[0] else conditional_trial
            runner.prepare(args)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("baseline", "site", "targets", "output"):
        cli.add_argument("--" + name, type=Path, required=True)
    cli.add_argument("--fixtures", type=Path)
    cli.add_argument("--load", type=Path)
    args = cli.parse_args()
    if bool(args.fixtures) != bool(args.load):
        cli.error("supply both --fixtures and --load")
    report, plans = schedule(*(json.loads(p.read_text()) for p in (args.baseline, args.site, args.targets)))
    args.output.mkdir(exist_ok=False, parents=True)
    for name, plan in plans.items():
        path = args.output / name / "plan.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(plan, indent=2))
    (args.output / "schedule.json").write_text(json.dumps(report, indent=2))
    if args.fixtures:
        prepare_windows(args.output, report, plans, args.fixtures, json.loads(args.load.read_text()))
    print(json.dumps(report["summary"]))

"""Offline checks with invented endpoints, fixture data and image digests."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from uuid import UUID

from admission import admission
from catalog import ENGINES, HOSTS, ROLES, SOCIAL_HOSTS, has_social_target
from check_target import check
from fixture import generate
from local_replication import OPS, check_external, schedule
from plan import example_target
from render import PORT, render


def inputs():
    site = dict(app="192.0.2.1", data="192.0.2.2", load="192.0.2.3", metrics="192.0.2.4",
                data_host="data.example.test", redis_port=6380,
                proxy_ports={r: dict(primary=15000+i, standby=16000+i) for i, r in enumerate(ROLES)})
    targets = {e: example_target(e) for e in ENGINES}
    for target in targets.values():
        for role, stores in target["stores"].items():
            for side, store in stores.items():
                store.update(host=site["data_host"], port=site["proxy_ports"][role][side])
    rows = []
    for e in ENGINES:
        for host in (*SOCIAL_HOSTS, "micronaut", "quarkus-orm"):
            if host == "jooq" and not has_social_target(host, e):
                continue
            for caller in HOSTS[host][-1]:
                loads = [(op, 25) for op in OPS]
                if host in ("spring-r2dbc", "quarkus-orm"):
                    loads.extend([(op, 100) for op in OPS] + [("ordered-feed-page", 25)])
                for op, rate in loads:
                    for i in range(3):
                        pair = f"{e}|{host}|{caller}|{op}|{rate}"
                        for order, arm in enumerate("AC" if host == "jooq" else "ABC", 1):
                            rows.append(dict(engine=e, host=host, caller=caller, arm=arm, rate=rate,
                                             workload=op, pair=pair, block=f"{pair}|{i}", order=order))
    return dict(profile="january-local", site="local", windows=[["warmup", 10], ["pilot", 60]], trials=rows), site, targets


def synthetic_freeze(plan, images):
    if plan["arm"] == "A":
        return None
    host, engine = plan["host"], plan["engine"]
    return dict(source_commit="a"*40, adapter="example", required_operations=["read"],
                comparison_deployment=dict(host=host, engine=engine, arm=plan["arm"],
                                           images={r: images[r] for r in PORT}),
                published_candidate=dict(commit="b"*40, release="https://github.com/example/test/releases/tag/v1",
                                         coordinates={"example:provider": "c"*64},
                                         driver_coordinates={engine: {"example:driver": "d"*64}}),
                roles={r: dict(role=r, engine=engine, host=host,
                               libraries={"provider-1.jar": "c"*64, "driver-1.jar": "d"*64}) for r in PORT})


class LocalReplicationTests(unittest.TestCase):
    def test_grid(self):
        baseline, site, targets = inputs()
        before = copy.deepcopy(baseline)
        report, plans = schedule(baseline, site, targets)
        self.assertEqual(before, baseline)
        self.assertEqual(report["completed"], 0)
        self.assertEqual(len(plans), 636)
        self.assertEqual(len(report["trials"]), 6372)
        self.assertEqual(sum(t["target"] in plans for t in report["trials"]), 3816)
        self.assertEqual(sum(p["instances_per_role"] == 2 and p["database_topology"] == "primary-standby"
                             and p["read_routing"] == "primary" and p.get("postgresql_replication_ack") != "remote_apply"
                             for p in plans.values()), 141)
        with self.assertRaisesRegex(ValueError, "preparation-only"):
            admission(None, next(iter(plans.values())), {}, {})
        infra = ("redis", "prometheus", "grafana", "keycloak", "keycloak-db", "vault", "vault-init")
        base = {"services": {name: {} for name in (*infra, "frontend")}}
        for role in PORT:
            base["services"][role+"-service"] = dict(environment=["CACHE_HOST=redis", "DB_HOST=localhost"],
                                                     depends_on={"redis": {}})
        images = {k: k+"@sha256:"+"1"*64 for k in (*PORT, "frontend", "router")}
        images["infrastructure"] = {k: k+"@sha256:"+"2"*64 for k in infra}
        with tempfile.TemporaryDirectory() as tmp:
            for e in ENGINES:
                generate(e, "sample", 4, UUID(int=123), Path(tmp)/e)
            for p in plans.values():
                fixture = Path(tmp)/p["engine"]
                model = render(base, p, images, fixture, site["app"], integration_freeze=synthetic_freeze(p, images))
                for role in PORT:
                    service = model["services"][role+"-instances"]
                    service["user"] = "65532:65532"
                    service["mem_limit"] = int(service["mem_limit"][:-1])*1024**2
                check(model, p, images, fixture)
                self.assertEqual(model["services"]["gateway-instances"]["environment"]["CACHE_HOST"], site["data_host"])
            env = model["services"]["tweet-instances"]["environment"]
            for key in ("DB_HOST", "CACHE_HOST", "SPRING_DATA_REDIS_URL"):
                with self.assertRaises(ValueError):
                    original = env.get(key)
                    env[key] = "localhost"
                    check_external(model, p)
                if original is None:
                    del env[key]
                else:
                    env[key] = original
            model["services"]["redis"] = {}
            with self.assertRaises(ValueError):
                check_external(model, p)

    def test_invalid_inputs(self):
        for action in ("loopback", "budget", "proxy", "duplicate", "hosted", "unmatched"):
            baseline, site, targets = inputs()
            if action == "loopback":
                site["app"] = "127.0.0.1"
            elif action == "budget":
                targets["postgresql"]["budget_per_role"]["workers"] = 7
            elif action == "proxy":
                targets["postgresql"]["stores"]["user"]["primary"]["host"] = "localhost"
            elif action == "unmatched":
                baseline["trials"][1]["block"] = "unmatched"
            elif action == "duplicate":
                baseline["trials"][1] = baseline["trials"][0]
            else:
                baseline["site"] = "hosted"
            with self.assertRaises(ValueError, msg=action):
                schedule(baseline, site, targets)

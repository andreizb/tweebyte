#!/usr/bin/env python3
"""Build and operate one owned Tweebyte fixture using Docker Compose."""
import argparse
from hashlib import sha256
import fcntl
import json
import os
from pathlib import Path
import platform
import re
import secrets
import subprocess

import time
from urllib.error import URLError
from urllib.request import urlopen
from uuid import uuid4

from smoke import Api, exercise

ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS = ROOT / "testing-results" / "collections"
TOOLS = ROOT / "testing" / "collections"
PRESETS = {"sample": 4, "community": 800, "archive": 8000}
STACKS = {
    "jpa": ("backend/async/tweet-service", "Dockerfile", "benchmark"),
    "loom": ("backend/async/tweet-service", "Dockerfile", "benchmark,loom"),
    "spring": ("backend/reactive/tweet-service", "Dockerfile", "benchmark"),
    "jooq": ("backend/reactive", "jooq-persistence/Dockerfile", "benchmark,jooq"),
    "quarkus-orm": (".", "backend/collections-quarkus/Dockerfile", "unused"),
}
for _name in ("micronaut", "hibernate-stage", "hibernate-mutiny", "quarkus"):
    STACKS[_name] = ("backend/reactive", "provider.Dockerfile", "benchmark," + _name)
SECRETS = ("TWEEBYTE_DB_PASSWORD", "TWEEBYTE_TLS_KEYSTORE_PASSWORD", "TWEEBYTE_TLS_TRUSTSTORE_PASSWORD",
           "TWEEBYTE_ACTUATOR_PASSWORD", "TWEEBYTE_KC_CLIENT_SECRET", "COLLECTION_OWNER_TOKEN", "VAULT_TOKEN")


def run(argv, *, env=None, capture=False, data=None):
    result = subprocess.run(argv, cwd=ROOT, env=env, input=data, text=True, check=True,
                            stdout=subprocess.PIPE if capture else None)
    return result.stdout.strip() if capture else None


def write_json(path, info):
    with path.open("x") as out:
        json.dump(info, out, sort_keys=True, indent=2)
        out.write("\n")


class Platform:
    def __init__(self, args):
        self.args = args
        self.area = ARTIFACTS / args.project
        self.config = self.area / "target.json"
        self.envfile = self.area / "fixture.env"
        self.base = ["docker","compose","--project-directory",str(ROOT),"-p","twcoll-"+args.project,
                     "--env-file",str(self.envfile),"-f",str(ROOT/"deployment/collections/compose.yml")]
        self.variables = {}

    def initialize(self):
        if not self.envfile.exists():
            if self.args.action != "up":
                raise ValueError("Create the fixture with up first")
            with self.envfile.open("x") as out:
                for name in SECRETS:
                    out.write(name + "=" + secrets.token_hex(32) + "\n")
        generated = dict(line.split("=",1) for line in self.envfile.read_text().splitlines())
        if set(generated) != set(SECRETS):
            raise ValueError("Incomplete fixture ownership file")
        old = json.loads(self.config.read_text()) if self.config.exists() else {}
        if self.args.action == "up":
            stack = self.args.stack or old.get("stack", "spring")
            settings = {"stack":stack, "source":self.commit(), "oneWayMs":self.args.latency, "pool":self.args.pool,
                        "port":self.args.port, "java":self.args.java, "cache":self.args.cache, "ttl":self.args.ttl,
                        "fetchBatch":self.args.fetch_batch, "l2":self.args.entity_cache,
                        "cpuSet":getattr(self.args,"cpuset",None)}
        elif old:
            settings = old
        else:
            raise ValueError("Target has no recorded deployment")
        if settings.get("cpuSet"):
            if not re.fullmatch(r"[0-9]+(?:-[0-9]+)?(?:,[0-9]+(?:-[0-9]+)?)*",settings["cpuSet"]):
                raise ValueError("Invalid CPU set")
            self.base += ["-f",str(ROOT/"deployment/collections/cpu-set.yml")]
        self.settings = settings
        if settings.get("cache","direct") != "direct":
            self.base += ["--profile","cache"]
        stack = settings["stack"]
        context, dockerfile, profiles = STACKS[stack]
        if settings.get("l2",False):
            if stack not in ("jpa","loom"):
                raise ValueError("The entity-cache profile is supplied by the JPA targets")
            profiles += ",shelf-l2"
        if self.args.action == "up":
            pending = self.config.with_suffix(".tmp")
            pending.write_text(json.dumps(settings))
            pending.replace(self.config)
        source = settings.get("source") or self.commit()
        self.variables = {**os.environ, **generated,
                          "COLLECTION_IMAGE":"tweebyte-collections-"+stack+":"+source[:12],
                          "COLLECTION_CONTEXT":context, "COLLECTION_DOCKERFILE":dockerfile,
                          "COLLECTION_PROFILES":profiles,"COLLECTION_PROVIDER":stack,
                          "COLLECTION_ONE_WAY_MS":str(settings["oneWayMs"]),
                          "COLLECTION_POOL_SIZE":str(settings["pool"]),
                          "COLLECTION_PORT":str(settings["port"] if settings.get("cache","direct")=="direct" else 0),
                          "COLLECTION_CACHE_PORT":str(settings["port"]),
                          "COLLECTION_CACHE_MODE":settings.get("cache","direct"),
                          "COLLECTION_CACHE_IMAGE":"tweebyte-collections-cache:"+source[:12],
                          "COLLECTION_TTL_MS":str(settings.get("ttl",100)),
                          "COLLECTION_FETCH_BATCH":str(settings.get("fetchBatch",1)),
                          "COLLECTION_CPUSET":settings.get("cpuSet") or "",
                          "COLLECTION_JAVA_OPTIONS":settings["java"]}

    @staticmethod
    def commit():
        return run(["git","rev-parse","HEAD"], capture=True)

    def compose(self, *args, **opts):
        return run(self.base+list(args), env=self.variables, **opts)

    def psql(self, sql, **variables):
        args = ["exec","-T","db","psql","-XqtA","-U","postgres","-d","tweet_service_db","-v","ON_ERROR_STOP=1"]
        # Send the ownership token on stdin, keeping it out of argv and process listings.
        guard = "\\set owner '" + self.variables["COLLECTION_OWNER_TOKEN"] + "'\n"
        for key, val in variables.items():
            args += ["-v", key + "=" + str(val)]
        return self.compose(*args, capture=True, data=guard + sql)

    def endpoint(self):
        return "api" if self.settings.get("cache","direct") == "direct" else "cache"

    def url(self):
        return "http://" + self.compose("port",self.endpoint(),"9092",capture=True)

    def wait_api(self):
        url = self.url() + "/collections/owners/10000000-0000-4000-8000-000000000000/shelves?limit=1"
        for _ in range(150):
            try:
                with urlopen(url, timeout=3) as response:
                    if isinstance(json.load(response),list):
                        return
            except (URLError,TimeoutError,ValueError):
                pass
            time.sleep(2)
        raise ValueError("Collections API readiness failed; inspect the owned api container logs")

    def seed(self, preset, writers):
        self.psql((TOOLS/"seed.sql").read_text(), preset=preset, owners=PRESETS[preset], writers=writers)

    def reset_writes(self):
        self.psql((TOOLS/"reset-writes.sql").read_text())
        layers = int(self.settings.get("l2", False)) + int(self.settings.get("cache") in ("local", "redis"))
        if layers:
            time.sleep(layers * self.settings["ttl"] / 1000)

    def dataset(self):
        value = self.psql("select row_to_json(d) from collection_fixture.dataset d;")
        return json.loads(value) if value else None

    def up(self):
        a = self.args
        self.compose("up","-d","--wait","db")
        self.compose("exec","-T","db","sh","/collections/migrate.sh")
        data = self.dataset()
        if data is None:
            self.seed(a.preset, a.writers)
        elif data["preset"] != a.preset or data["writers"] != a.writers:
            raise ValueError("The existing fixture has a different dataset. Use reset to replace its synthetic rows.")
        self.compose("up","-d","--build","--remove-orphans",self.endpoint())
        self.wait_api()
        identity = {"source":self.commit(),"settings":self.settings,"services":self.running_services()}
        temp = self.area/"ready.tmp"
        temp.write_text(json.dumps(identity))
        temp.replace(self.area/"ready.json")
        print(self.url())

    def running_services(self):
        services = {}
        for service in dict.fromkeys(("api","db","proxy","redis","vault",self.endpoint())):
            container = self.compose("ps","-q",service,capture=True)
            if not container:
                raise ValueError("Container missing from the running fixture: "+service)
            image = run(["docker","inspect","--format","{{.Image}}",container],capture=True)
            services[service] = {"container":container,"image":image}
        return services

    def verified_images(self):
        ready = json.loads((self.area/"ready.json").read_text())
        services = self.running_services()
        if (ready.get("services") != services or ready.get("settings") != self.settings
                or ready.get("source") != self.commit() or ready["source"] != self.settings.get("source")):
            raise ValueError("The running containers, configuration or source changed; run up at the intended commit")
        return {name:service["image"] for name,service in services.items()}

    def smoke(self):
        self.verified_images()
        data = self.dataset()
        self.wait_api()
        outcome = exercise(self.url(), data["owners"])
        directory = self.receipt("smoke")
        write_json(directory/"result.json", {**outcome,"dataset":data,"source":self.commit(),**self.settings})
        print(directory)

    def cache_check(self):
        self.verified_images()
        if self.endpoint() == "api" and not self.settings.get("l2"):
            raise ValueError("Select an entity or service cache before running cache-check")
        client = Api(self.url())
        owner = "/owners/" + str(uuid4()) + "/shelves"
        header = client.call("POST", owner, {"title":"First title"}, 201)
        key = "/shelves/" + header["id"]
        sources = []
        if self.settings.get("cache") in ("local","redis"):
            sources.append((self.url(), "shelf_cache_requests_total", 'outcome="hit"'))
        if self.settings.get("l2"):
            sources.append(("http://"+self.compose("port","api","9092",capture=True), "shelf_orm_cache_hits", ""))
        if not sources:
            raise ValueError("The pass-through cache has no resident entries")
        def metric(url, name, label):
            with urlopen(url+"/actuator/prometheus",timeout=10) as response:
                lines=response.read().decode().splitlines()
            return sum(float(line.split()[-1]) for line in lines
                       if re.match(r"^"+re.escape(name)+r"(?:\{| )",line) and label in line)
        # Probe each layer independently. A service-cache hit would otherwise hide entity hits.
        hit_deltas = {}
        for url,name,label in sources:
            probe=Api(url)
            before=metric(url,name,label)
            for _ in range(8):
                if probe.call("GET",key)["revision"] != 0:
                    raise ValueError("Unexpected cached initial revision")
            delta=metric(url,name,label)-before
            if delta <= 0:
                raise ValueError("No observed cache hits for "+name)
            hit_deltas[name]=delta
        client.call("PUT",owner+"/"+header["id"],{"title":"Second title","revision":0})
        if client.call("GET",key)["revision"] != 1:
            raise ValueError("An acknowledged update returned a stale revision")
        self.psql("""BEGIN;
          SELECT 1 / (EXISTS(SELECT FROM collection_fixture.custody WHERE token=:'owner'))::int;
          UPDATE reading_shelf SET revision=revision+1,title='External edit' WHERE id=:'shelf'::uuid;
          COMMIT;""",shelf=header["id"])
        start=time.monotonic_ns()
        while True:
            visible=client.call("GET",key)
            elapsed=(time.monotonic_ns()-start)/1_000_000
            if elapsed > self.settings["ttl"]:
                raise ValueError("The external write was not observed within the lifetime after SQL acknowledgement")
            if visible["revision"]==2 and visible["title"]=="External edit":
                break
        directory=self.receipt("cache")
        write_json(directory/"result.json",{"status":"passed","hitDeltas":hit_deltas,
                  "externalWriteFirstObservedMs":elapsed,"lifetimeMs":self.settings["ttl"],"source":self.commit()})
        print(directory)

    def receipt(self, prefix):
        directory = self.area / "runs" / (prefix+"-"+uuid4().hex)
        directory.mkdir(parents=True, exist_ok=False)
        return directory

    def snapshot(self):
        service = self.compose("ps","-q","api", capture=True)
        cpu = self.compose("exec","-T","api","cat","/sys/fs/cgroup/cpu.stat",capture=True)
        micros = int(dict(line.split() for line in cpu.splitlines())["usage_usec"])
        db = json.loads(self.psql("""select json_build_object('calls',coalesce(sum(calls),0),'rows',coalesce(sum(rows),0),
          'execMs',coalesce(sum(total_exec_time),0)) from pg_stat_statements
          where dbid=(select oid from pg_database where datname=current_database())
          and query !~* 'pg_stat_statements|collection_fixture|pg_advisory';"""))
        return {"container":service,"serviceCpuMicros":micros,"database":db,"monotonicNs":time.monotonic_ns()}

    def workload(self, directory, label, seconds, dataset):
        a = self.args
        params = {"BASE_URL":"http://"+self.endpoint()+":9092","WINDOW":str(seconds)+"s",
                  "LEVEL":a.level,"MODE":a.mode,"WORKLOAD":a.workload,
                  "OWNERS":dataset["owners"],"WRITERS":dataset["writers"],"BATCH_SIZE":a.batch,
                  "PAGE_SIZE":a.page_size,"TREE_DEPTH":a.depth,"TREE_WIDTH":a.width,"READ_PERCENT":a.read_percent,
                  "VUS":a.vus,"MAX_VUS":a.max_vus}
        cmd = ["run","--rm","--no-deps","-T","--entrypoint","/bin/sh","-e","WINDOW_LABEL="+label,
               "--user",f"{os.getuid()}:{os.getgid()}",
               "-v",str(directory)+":/out"]
        for key, value in params.items():
            cmd += ["-e", f"{key}={value}"]
        self.compose(*cmd,"load","/scripts/k6-window.sh")

    def trial(self):
        a = self.args
        if a.vus > a.max_vus:
            raise ValueError("max-vus must cover preallocated VUs")
        data = self.dataset()
        directory = self.receipt(a.workload)
        images = self.verified_images()
        metadata = {"source":self.commit(),"stack":self.settings,"dataset":data,
                    "release":platform.release(),"architecture":platform.machine(),"runningImages":images,
                    "compose":run(["docker","compose","version","--short"],capture=True),
                    "image":run(["docker","image","inspect","--format","{{.Id}}",self.variables["COLLECTION_IMAGE"]],capture=True),
                    "arguments":vars(a),"seedSha256":file_hash(TOOLS/"seed.sql"),
                    "workloadSha256":file_hash(TOOLS/"load.js"),
                    "dirty":bool(run(["git","status","--porcelain"],capture=True))}
        write_json(directory/"inputs.json",metadata)
        self.wait_api()
        try:
            for i in range(1, a.repeats+1):
                out = directory / str(i)
                out.mkdir()
                if a.workload in ("bookmark","edit","mixed"):
                    self.reset_writes()
                self.workload(out,"warmup",a.warmup,data)
                if a.workload in ("bookmark","edit","mixed"):
                    self.reset_writes()
                begin = self.snapshot()
                self.workload(out,"measure",a.seconds,data)
                end = self.snapshot()
                generator = generator_usage(out,"measure")
                if generator["capacityFraction"] > a.max_generator_cpu:
                    raise ValueError("Load generator exceeded the configured CPU headroom")
                metrics = json.loads((out/"measure.json").read_text())["metrics"]
                commits = int(metrics.get("committed_writes",{}).get("count",0))
                reads = int(metrics.get("completed_reads",{}).get("count",0))
                total = int(metrics.get("iterations",{}).get("count",0))
                if (begin["container"] != end["container"] or end["serviceCpuMicros"]<begin["serviceCpuMicros"]
                        or total == 0 or reads + commits != total or metrics["operation_failed"]["value"] != 0
                        or metrics.get("dropped_iterations",{}).get("count",0) != 0
                        or (a.workload in ("bookmark","edit") and commits != total)):
                    raise ValueError("Operation, CPU, or load-generator counters failed admission")
                self.psql((TOOLS/"write-oracle.sql").read_text(), workload=a.workload, commits=commits,batch=a.batch)
                write_json(out/"observations.json",{"before":begin,"after":end,"reads":reads,"commits":commits,"completed":total,
                           "cpuMicrosPerOperation":(end["serviceCpuMicros"]-begin["serviceCpuMicros"])/total,
                           "databaseCallsDelta":end["database"]["calls"]-begin["database"]["calls"],
                           "generator":generator})
            write_json(directory/"finished.json",{"status":"passed","repetitions":a.repeats})
        except Exception as err:
            write_json(directory/"failed.json",{"status":"failed","type":type(err).__name__})
            raise
        finally:
            print(directory)


def generator_usage(directory, label):
    def read(suffix):
        return (directory/(label+"-"+suffix)).read_text().strip()
    def micros(suffix):
        return int(dict(line.split() for line in read(suffix).splitlines())["usage_usec"])
    cpus = set()
    for interval in read("cpuset.txt").split(","):
        ends = [int(part) for part in interval.split("-")]
        cpus.update(range(ends[0], ends[-1]+1))
    quota, period = read("cpu.max").split()
    cores = len(cpus) if quota=="max" else min(len(cpus),int(quota)/int(period))
    elapsed = float(read("uptime-after.txt"))-float(read("uptime-before.txt"))
    used = micros("cpu-after.stat")-micros("cpu-before.stat")
    if cores <= 0 or elapsed <= 0 or used < 0:
        raise ValueError("Invalid generator CPU observation")
    return {"cpuMicros":used,"elapsedSeconds":elapsed,"availableCores":cores,
            "capacityFraction":used/(1_000_000*elapsed*cores)}


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def positive(raw):
    value=int(raw)
    if value < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return value


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project", default="reading")
    subs=p.add_subparsers(dest="action",required=True)
    up=subs.add_parser("up")
    up.add_argument("--stack",choices=STACKS)
    up.add_argument("--latency",type=int,choices=range(0,1001),metavar="ONE_WAY_MS",default=0)
    up.add_argument("--pool",type=positive,default=16)
    up.add_argument("--cpuset",help="Docker CPU indices for the API, for example 0-1")
    up.add_argument("--cache",choices=("direct","pass","local","redis"),default="direct")
    up.add_argument("--ttl",type=positive,default=100)
    up.add_argument("--entity-cache",action="store_true")
    up.add_argument("--fetch-batch",type=positive,default=1)
    up.add_argument("--port",type=int,default=0,help="Loopback port; zero selects a free port")
    up.add_argument("--java",default="-Xms512m -Xmx512m -XX:ActiveProcessorCount=2")
    reset=subs.add_parser("reset")
    for branch in (up,reset):
        branch.add_argument("--preset",choices=PRESETS,default="sample")
        branch.add_argument("--writers",type=positive,default=1024)
    for action in ("down","smoke","url","cache-check"):
        subs.add_parser(action)
    trial=subs.add_parser("trial")
    trial.add_argument("--workload",choices=["lookup","page","catalog","tree","bookmark","edit","mixed"],required=True)
    trial.add_argument("--read-percent",type=int,choices=range(101),metavar="0-100",default=80)
    trial.add_argument("--mode",choices=["open","closed"],default="open")
    for name,default in (("level",1),("vus",8),("max-vus",32),("warmup",3),("seconds",5),("repeats",2),
                         ("batch",4),("page-size",3),("width",2)):
        trial.add_argument("--"+name,type=positive,default=default)
    trial.add_argument("--depth",type=int,choices=range(4),default=2)
    trial.add_argument("--max-generator-cpu",type=float,default=0.9)
    a=p.parse_args()
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,29}",a.project):
        p.error("project must be a short lowercase name")
    if a.action == "trial" and not 0 < a.max_generator_cpu <= 1:
        p.error("max-generator-cpu must be in (0, 1]")
    if a.action == "up" and not 0 <= a.port <= 65535:
        p.error("port must be 0 through 65535")
    if a.action == "up" and a.cache in ("local","redis") and a.ttl > 60000:
        p.error("the response cache supports TTL up to 60000 milliseconds")
    if a.action == "trial" and (a.batch > 64 or a.page_size > 64 or a.width > 5):
        p.error("the API supports batches and pages up to 64 and tree width up to 5")
    os.umask(0o077)
    target=Platform(a)
    target.area.mkdir(parents=True,exist_ok=True)
    with (target.area/"lock").open("a") as handle:
        fcntl.flock(handle,fcntl.LOCK_EX)
        target.initialize()
        if a.action=="up": target.up()
        elif a.action=="url": print(target.url())
        elif a.action=="down": target.compose("down","--remove-orphans")
        elif a.action=="reset":
            target.compose("stop",*dict.fromkeys((target.endpoint(),"api")))
            target.seed(a.preset,a.writers)
            target.compose("start",*dict.fromkeys(("api",target.endpoint())))
            target.wait_api()
        elif a.action=="smoke": target.smoke()
        elif a.action=="cache-check": target.cache_check()
        else: target.trial()


if __name__=="__main__":
    main()

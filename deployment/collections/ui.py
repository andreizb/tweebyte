#!/usr/bin/env python3
"""Start the authenticated Tweebyte SPA and its required services on loopback."""
import argparse
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from urllib.parse import urlsplit
from uuid import UUID

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "testing/collections"))
from db_demo import install as install_portable_demo

STATE=ROOT/"testing-results"/"collections-ui"
COMPOSE=ROOT/"deployment"/"docker-compose"
STACKS=("async","loom","reactive","jooq","micronaut","quarkus","quarkus-orm","hibernate-stage","hibernate-mutiny")
JDK="eclipse-temurin:25.0.5.1_2-jdk-noble@sha256:c7eef3dfeb81468533ea48c67bddaa8c7ca916454259e4d0d734d12bcff8e125"


def private_target(raw):
    url=urlsplit(raw)
    if (url.scheme not in ("http","https") or url.path not in ("","/") or url.query or url.fragment or
            not url.hostname or url.username or url.password or not url.port):
        raise argparse.ArgumentTypeError("use a private HTTP(S) origin with an explicit port")
    if url.hostname!="host.docker.internal":
        try:
            ip=ipaddress.ip_address(url.hostname)
        except ValueError:
            raise argparse.ArgumentTypeError("use a private IP or host.docker.internal") from None
        if not (ip.is_private and not ip.is_unspecified and not ip.is_multicast):
            raise argparse.ArgumentTypeError("use a private service address reachable by the gateway")
    return raw.rstrip("/")+"/"


def seed(compose, env, viewer, owners):
    source = ROOT / "testing" / "collections"
    preamble = "\\getenv viewer TWEEBYTE_SEED_VIEWER\n\\getenv owners TWEEBYTE_SEED_OWNERS\n" + (source / "demo-functions.sql").read_text()
    seed_env = dict(env, TWEEBYTE_SEED_VIEWER=str(viewer), TWEEBYTE_SEED_OWNERS=str(owners))
    for service, script in (("user", "users"), ("tweet", "tweets"), ("interaction", "follows")):
        sql = preamble + "\n" + (source / f"demo-{script}.sql").read_text()
        subprocess.run(["docker", "compose", *compose, "exec", "-T", "-e", "TWEEBYTE_SEED_VIEWER", "-e", "TWEEBYTE_SEED_OWNERS",
                        service + "-service-db", "psql", "-Xq", "-U", "postgres", "-d", service + "_service_db",
                        "-v", "ON_ERROR_STOP=1"], input=sql, text=True, cwd=ROOT, env=seed_env, check=True)
    print(f"Seeded {owners} readers, {owners * 256} posts and {owners * 7} collections for {viewer}.")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("up","down","seed"))
    parser.add_argument("--owner",type=UUID,help="Registered demo account's profile UUID for seed")
    presets = {"sample":4, "community":800, "archive":8000}
    parser.add_argument("--preset",choices=presets,default="sample")
    parser.add_argument("--stack",choices=STACKS,default="reactive")
    parser.add_argument("--port",type=int,default=8180)
    parser.add_argument("--collections-url",type=private_target,help="private portable Collections origin reachable from the gateway")
    parser.add_argument("--collections-fixture",type=Path,help="portable manifest directory used for demo seeding")
    parser.add_argument("--fixture-id",type=UUID,help="custody UUID of the portable UI fixture")
    args=parser.parse_args()
    if args.action=="seed" and args.owner is None:
        parser.error("seed requires the UUID of a registered demo account in --owner")
    if args.collections_url and args.stack=="quarkus-orm":
        parser.error("choose either the embedded Quarkus service or an external Collections URL")
    if args.action=="seed" and args.collections_url and (not args.collections_fixture or not args.fixture_id):
        parser.error("portable UI seed requires --collections-fixture and --fixture-id")
    if (args.collections_fixture or args.fixture_id) and (not args.collections_url or args.action!="seed"):
        parser.error("portable fixture arguments apply to seed with --collections-url")
    if not 1 <= args.port <= 65535:
        parser.error("choose a port from 1 to 65535")
    os.umask(0o077)
    STATE.mkdir(parents=True,exist_ok=True)
    tls=STATE/"tls"
    tls.mkdir(exist_ok=True)
    with (STATE/"lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        conf=STATE/"fixture.env"
        if not conf.exists():
            if args.action=="down": return
            if args.action=="seed":
                parser.error("start the UI and register a demo account before seeding")
            with conf.open("x") as output:
                for name in ("VAULT_TOKEN","TWEEBYTE_DB_PASSWORD","TWEEBYTE_ACTUATOR_PASSWORD","TWEEBYTE_TLS_KEYSTORE_PASSWORD",
                             "TWEEBYTE_TLS_TRUSTSTORE_PASSWORD","TWEEBYTE_KC_CLIENT_SECRET","KEYCLOAK_ADMIN_PASSWORD",
                             "KEYCLOAK_DB_PASSWORD"):
                    output.write(name+"="+secrets.token_hex(32)+"\n")
                output.write("TWEEBYTE_LLM_API_KEY=synthetic-unused\n")
        env=dict(os.environ,**dict(line.split("=",1) for line in conf.read_text().splitlines()))
        env.update(TWEEBYTE_TLS_DIR=str(tls),TWEEBYTE_SERVICE_USER=f"{os.getuid()}:{os.getgid()}",
                   FRONTEND_PORT=str(args.port),ASYNC_ADDITIONAL_PROFILES="loom" if args.stack=="loom" else "",
                   AI_BACKEND="mock",IMAGE_PREFIX="tweebyte-collections-ui",TAG="local")
        layer="async" if args.stack in ("async","loom") else "reactive"
        cmd=["--project-directory",str(ROOT),"-p","twcoll-ui","--env-file",str(conf),
             "--profile","full","-f",str(COMPOSE/"infrastructure.yml"),"-f",str(COMPOSE/(layer+".yml"))]
        services = ["frontend","keycloak"]
        if args.stack=="quarkus-orm":
            cmd+=["-f",str(ROOT/"deployment/collections/ui-quarkus-orm.yml")]
            services.append("collections-native")
        elif args.stack not in ("async","loom","reactive"):
            cmd+=["-f",str(COMPOSE/(args.stack+".yml"))]
        if args.collections_url:
            env["TWEEBYTE_COLLECTIONS_TARGET"]=args.collections_url
            cmd+=["-f",str(ROOT/"deployment/collections/ui-external-collections.yml")]
        cmd+=["-f",str(COMPOSE/"frontend.yml"),"-f",str(ROOT/"deployment/collections/ui-private.yml")]
        if args.action=="down":
            subprocess.run(["docker","compose",*cmd,"down","--remove-orphans"],cwd=ROOT,env=env,check=True)
            return
        if args.action=="seed":
            if args.collections_url:
                manifest = json.loads((args.collections_fixture/"manifest.json").read_text())
                if manifest["preset"]!=args.preset:
                    parser.error("the UI preset and the portable fixture must agree")
            seed(cmd, env, args.owner, presets[args.preset])
            if args.collections_url:
                install_portable_demo(args.collections_fixture, args.fixture_id, args.owner)
                print("Portable demo projection verified.")
            return
        subprocess.run(["docker","run","--rm","--user",env["TWEEBYTE_SERVICE_USER"],
                 "-e","TWEEBYTE_TLS_KEYSTORE_PASSWORD","-e","TWEEBYTE_TLS_TRUSTSTORE_PASSWORD",
                 "-v",str(tls)+":/tls","-v",str(COMPOSE/"tls/gen-certs.sh")+":/generator.sh:ro",
                 "-v",str(ROOT/"deployment/collections/prepare-pki.sh")+":/prepare.sh:ro",
                 JDK,"sh","/prepare.sh"],cwd=ROOT,env=env,check=True)
        subprocess.run(["docker","compose",*cmd,"up","-d","--build","--remove-orphans","--wait",*services],cwd=ROOT,env=env,check=True)
        print(f"http://127.0.0.1:{args.port}/shelves")


if __name__=="__main__":
    main()

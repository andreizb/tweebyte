#!/usr/bin/env python3
"""Start the authenticated Tweebyte SPA and its required services on loopback."""
import argparse
import fcntl
import os
from pathlib import Path
import secrets
import subprocess
from uuid import UUID

ROOT=Path(__file__).resolve().parents[2]
STATE=ROOT/"testing-results"/"collections-ui"
COMPOSE=ROOT/"deployment"/"docker-compose"
STACKS=("async","loom","reactive","jooq","micronaut","quarkus","quarkus-orm","hibernate-stage","hibernate-mutiny")
JDK="eclipse-temurin:25.0.5.1_2-jdk-noble@sha256:c7eef3dfeb81468533ea48c67bddaa8c7ca916454259e4d0d734d12bcff8e125"


def command(argv, env):
    subprocess.run(argv,cwd=ROOT,env=env,check=True)


def seed(cmd, env, viewer, owners):
    source = ROOT / "testing" / "collections"
    preamble = (source / "demo-functions.sql").read_text()
    for service, script in (("user", "users"), ("tweet", "tweets"), ("interaction", "follows")):
        sql = preamble + "\n" + (source / f"demo-{script}.sql").read_text()
        psql = ["exec", "-T", service + "-service-db", "psql", "-Xq", "-U", "postgres",
                "-d", service + "_service_db", "-v", "ON_ERROR_STOP=1",
                "-v", f"viewer={viewer}", "-v", f"owners={owners}"]
        subprocess.run(cmd + psql, input=sql, text=True, cwd=ROOT, env=env, check=True)
    print(f"Seeded {owners} readers, {owners * 256} posts and {owners * 7} collections for {viewer}.")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("up","down","seed"))
    parser.add_argument("--owner",type=UUID,help="Registered demo account's profile UUID for seed")
    presets = {"sample":4, "community":800, "archive":8000}
    parser.add_argument("--preset",choices=presets,default="sample")
    parser.add_argument("--stack",choices=STACKS,default="reactive")
    parser.add_argument("--port",type=int,default=8180)
    args=parser.parse_args()
    if args.action=="seed" and args.owner is None:
        parser.error("seed requires the UUID of a registered demo account in --owner")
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
        cmd=["docker","compose","--project-directory",str(ROOT),"-p","twcoll-ui","--env-file",str(conf),
             "--profile","full","-f",str(COMPOSE/"infrastructure.yml"),"-f",str(COMPOSE/(layer+".yml"))]
        services = ["frontend","keycloak"]
        if args.stack=="quarkus-orm":
            cmd+=["-f",str(ROOT/"deployment/collections/ui-quarkus-orm.yml")]
            services.append("collections-native")
        elif args.stack not in ("async","loom","reactive"):
            cmd+=["-f",str(COMPOSE/(args.stack+".yml"))]
        cmd+=["-f",str(COMPOSE/"frontend.yml"),"-f",str(ROOT/"deployment/collections/ui-private.yml")]
        if args.action=="down":
            command(cmd+["down","--remove-orphans"],env)
            return
        if args.action=="seed":
            seed(cmd, env, args.owner, presets[args.preset])
            return
        command(["docker","run","--rm","--user",env["TWEEBYTE_SERVICE_USER"],
                 "-e","TWEEBYTE_TLS_KEYSTORE_PASSWORD","-e","TWEEBYTE_TLS_TRUSTSTORE_PASSWORD",
                 "-v",str(tls)+":/tls","-v",str(COMPOSE/"tls/gen-certs.sh")+":/generator.sh:ro",
                 "-v",str(ROOT/"deployment/collections/prepare-pki.sh")+":/prepare.sh:ro",
                 JDK,"sh","/prepare.sh"],env)
        command(cmd+["up","-d","--build","--remove-orphans","--wait",*services],env)
        print(f"http://127.0.0.1:{args.port}/shelves")


if __name__=="__main__":
    main()

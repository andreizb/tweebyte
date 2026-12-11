"""Compare published Quarkus BOMs with the native shared pins using Maven Central metadata."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.request import urlopen
import xml.etree.ElementTree as ET

from register import PINS

CENTRAL = "https://repo.maven.apache.org/maven2"
SHARED = ("org.hibernate.orm:hibernate-core", "org.hibernate.reactive:hibernate-reactive-core", "io.vertx:vertx-core",
          "io.smallrye.reactive:mutiny", "jakarta.persistence:jakarta.persistence-api")
EXTRA = ("io.vertx:vertx-pg-client", "io.quarkus:quarkus-hibernate-reactive", "io.quarkus:quarkus-reactive-pg-client",
         "io.smallrye.reactive:smallrye-mutiny-vertx-pg-client", "io.projectreactor:reactor-core")


def fetch(url):
    with urlopen(url, timeout=30) as response:
        return response.read()


def versions():
    url = CENTRAL + "/io/quarkus/platform/quarkus-bom/maven-metadata.xml"
    metadata = ET.fromstring(fetch(url))
    released, earlier = [], {}
    for node in metadata.findall("./versioning/versions/version"):
        version = node.text
        if not re.fullmatch(r"\d+\.\d+\.\d+(?:\.\d+)?", version):
            continue
        components = tuple(map(int, version.split(".")))
        major, minor = components[:2]
        if major > 3 or major == 3 and minor >= 33:
            released.append(version)
        else:
            key = (major, minor)
            if components > earlier.get(key, ()):
                earlier[key] = components
    return sorted(set(released) | {".".join(map(str, v)) for v in earlier.values()}, key=lambda v: tuple(map(int, v.split("."))))


def examine(version):
    for group in ("io/quarkus/platform", "io/quarkus"):
        url = f"{CENTRAL}/{group}/quarkus-bom/{version}/quarkus-bom-{version}.pom"
        try:
            data = fetch(url)
        except HTTPError as failure:
            if failure.code == 404:
                continue
            raise
        tree = ET.fromstring(data)
        nodes = tree.findall("./{*}dependencyManagement/{*}dependencies/{*}dependency")
        deps = {n.findtext("{*}groupId") + ":" + n.findtext("{*}artifactId"): n.findtext("{*}version") for n in nodes}
        selected = {ga: deps.get(ga) for ga in SHARED + EXTRA}
        return {"release": version, "bom": url, "sha256": sha256(data).hexdigest(), "versions": selected,
                "differences": [ga for ga in SHARED if selected[ga] != PINS["shared"][ga]]}
    return {"release": version, "missing_bom": True}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    with ThreadPoolExecutor(max_workers=4) as workers:
        rows = list(workers.map(examine, versions()))
    with args.out.open("x") as out:
        json.dump({"scope": "All GA releases from 3.33 onward and the newest published patch of each earlier minor line",
                   "pins": {ga: PINS["shared"][ga] for ga in SHARED}, "candidates": rows}, out, indent=2)
        out.write("\n")

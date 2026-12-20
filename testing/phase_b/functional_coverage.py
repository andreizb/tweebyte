"""Export JaCoCo measurements from the same packaged classes used by the functional tests."""
import argparse
from contextlib import contextmanager
from io import BytesIO
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from uuid import uuid4
from urllib.request import urlopen
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from register import file_sha
from package_matrix import bundle_key


BACKEND = Path("backend")
HARNESS = Path("testing/functional-equivalence")
CLI = HARNESS / "target/jacoco-cli.jar"
PROVIDERS = ("sql-provider-spi", "sql-provider-spring", "quarkus-persistence", "micronaut-persistence",
             "hibernate-persistence", "jooq-persistence")
PROFILES = ("quarkus", "micronaut", "hibernate-stage", "hibernate-mutiny")
COLLECTIONS = {"jpa": "collections-jpa", "spring": "collections-r2dbc", "quarkus-orm": "collections-quarkus"}


def output(*args):
    return subprocess.check_output(args, text=True).strip()


@contextmanager
def image_container(image):
    container = output("docker", "create", image)
    try:
        yield container
    finally:
        subprocess.run(["docker", "rm", "-v", container], check=True, stdout=subprocess.DEVNULL)


def classes(archives, dest, transformed):
    application = {}
    overrides = {}
    if transformed is not None:
        with ZipFile(transformed) as augmentation:
            overrides = {name: augmentation.read(name) for name in augmentation.namelist() if name.endswith(".class")}
    for archive in archives:
        with ZipFile(archive) as jar:
            read_classes(jar, application)
    if not application:
        raise ValueError(f"No application classes in {archives}")
    with ZipFile(dest, "w") as selected:
        for path, original in application.items():
            selected.writestr(path, overrides.get(path, original))


def read_classes(jar, application):
    for name in jar.namelist():
        path = name.removeprefix("BOOT-INF/classes/")
        if path.startswith("ro/tweebyte/") and path.endswith(".class"):
            data = jar.read(name)
            if application.setdefault(path, data) != data:
                raise ValueError(f"Different packaged classes share {path}")
        if name.startswith("BOOT-INF/lib/") and any(Path(name).name.startswith(p + "-") for p in PROVIDERS):
            with ZipFile(BytesIO(jar.read(name))) as provider:
                read_classes(provider, application)


def quarkus_transport(package):
    jars = sorted((package / "lib/main").glob("io.vertx.vertx-core-*.jar"))
    if len(jars) != 1:
        raise ValueError(f"Expected one packaged Vert.x core JAR: {jars}")
    version = re.fullmatch(r"io\.vertx\.vertx-core-([45])\.[0-9][0-9A-Za-z.\-]*\.jar", jars[0].name)
    if version is None:
        raise ValueError(f"Unsupported Vert.x transport in {jars[0].name}")
    return "vertx" + version[1]


def report(archives, execution, modules, dest, shared=(), transformed=None, transport=None):
    sources = {}
    files = list(shared)
    for module in modules:
        for root in module.glob("src/*/java"):
            source_set = root.parent.name
            if source_set == "test" or (transport and source_set in {"vertx4", "vertx5"} and source_set != transport):
                continue
            files.extend(root.rglob("*.java"))
    for path in files:
        relative = path.relative_to(next(p for p in path.parents if p.name == "java")).as_posix()
        sources.setdefault(relative, set()).add(path)
    target = dest / "target"
    xml = target / "site/jacoco/jacoco.xml"
    xml.parent.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as temp:
        java = Path(temp) / "application-classes.jar"
        classes(archives, java, transformed)
        result = subprocess.run(["java", "-jar", CLI, "report", execution, "--classfiles", java, "--xml", xml],
                                check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if "does not match" in result.stdout:
            raise ValueError("JaCoCo class mismatch: " + "\n".join(line for line in result.stdout.splitlines()
                                                                 if "does not match" in line))
    data = ET.parse(xml)
    included = set()
    covered = 0
    for package in data.getroot().findall("package"):
        for file in package.findall("sourcefile"):
            key = package.get("name") + "/" + file.get("name")
            paths = sources.get(key, set())
            if not paths:
                package.remove(file)
                continue
            if len(paths) != 1:
                raise ValueError(f"Ambiguous application source for {key}: {sorted(paths)}")
            included.update(paths)
            covered += sum(int(line.get("ci")) > 0 for line in file.findall("line"))
    if not covered:
        raise ValueError(f"No covered application lines in {execution}")
    data.write(xml, encoding="utf-8", xml_declaration=True)
    inputs = target / "maven-status/maven-compiler-plugin/compile/functional/inputFiles.lst"
    inputs.parent.mkdir(parents=True)
    inputs.write_text("".join(f"{path.as_posix()}\n" for path in sorted(included)))
    print(f"{dest}: {covered} covered lines from {len(included)} source files")


def adapter(profile, out):
    for role in ("user-service", "tweet-service", "interaction-service"):
        execution = Path("testing-results/functional-equivalence/jacoco") / profile / (role + ".exec")
        with tempfile.TemporaryDirectory() as temp, image_container(f"tweebyte-{role}-{profile}:local") as container:
            package = Path(temp) / "package"
            subprocess.run(["docker", "cp", container + ":/app", package], check=True)
            if profile == "quarkus":
                archives = [*sorted((package / "app").glob("*.jar")), *sorted((package / "lib/main").glob("ro.tweebyte.*.jar"))]
            else:
                archives = [package / "app.jar", *(jar for jar in sorted((package / "lib").glob("*.jar"))
                                                  if any(jar.name.startswith(p + "-") for p in PROVIDERS))]
            augmented = package / "quarkus/transformed-bytecode.jar"
            modules = [BACKEND / "reactive" / name for name in (role, *PROVIDERS)]
            report(archives, execution, modules, out / role, transformed=augmented if augmented.is_file() else None,
                   transport=quarkus_transport(package) if profile == "quarkus" else None)


def native_hibernate(profile, bundles, receipt, out):
    evidence = json.loads(receipt.read_text())
    folder = bundles / bundle_key(profile, "tweet")
    archive = folder / "app.jar"
    execution = receipt.parent / "tweet" / "jacoco.exec"
    if (evidence.get("host") != profile or evidence.get("error")
            or not evidence.get("collections")):
        raise ValueError("the mapped Collections contract must pass before exporting coverage")
    if (evidence["packages"]["tweet"] != file_sha(archive)
            or evidence["coverage_execution_sha256"] != file_sha(execution)):
        raise ValueError("coverage execution data or the tested application has changed")
    module = BACKEND / "reactive" / "tweet-service"
    mapped = sorted((module / "src/hibernate/java").rglob("*.java"))
    report([archive], execution, [], out, shared=mapped)
    data = ET.parse(out / "target/site/jacoco/jacoco.xml")
    shelf = data.find(".//sourcefile[@name='HibernateShelfStore.java']")
    if shelf is None or sum(int(line.get("ci")) > 0 for line in shelf.findall("line")) < 20:
        raise ValueError("no substantive coverage of the mapped shelf store")



def collections(stack, out):
    project = "cov-" + stack.split("-")[0] + "-" + uuid4().hex[:7]
    local = ["python3", "testing/collections/db_local.py"]
    options = ["--project", project, "--stack", stack, "--engine", "postgresql", "--writers", "4"]
    module = BACKEND / COLLECTIONS[stack]
    try:
        subprocess.run([*local, "up", *options, "--jacoco-agent", HARNESS / "target/jacoco-agent.jar"], check=True)
        smoke = json.loads(output("python3", "testing/collections/smoke.py", "--url", "http://127.0.0.1:9192", "--owners", "4"))
        with urlopen("http://127.0.0.1:9192/collections/diagnostics/storage", timeout=15) as response:
            storage = json.load(response)
        if (storage["engine"], storage["route"], storage["serverRole"]) != ("postgresql", "primary", "primary"):
            raise ValueError(f"Unexpected database identity in {stack}: {storage}")
        container = output("docker", "ps", "-q", "--filter", "label=com.docker.compose.project=twportable-" + project,
                           "--filter", "label=com.docker.compose.service=api")
        subprocess.run(["docker", "stop", container], check=True)
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            execution = work / "app.exec"
            subprocess.run(["docker", "cp", container + ":/tmp/tweebyte.exec", execution], check=True)
            shared = []
            transformed = None
            if stack == "quarkus-orm":
                subprocess.run(["docker", "cp", container + ":/app/app", work / "app"], check=True)
                archive, = (work / "app").glob("*.jar")
                transformed = work / "transformed.jar"
                subprocess.run(["docker", "cp", container + ":/app/quarkus/transformed-bytecode.jar", transformed], check=True)
            else:
                pom = ET.parse(module / "pom.xml")
                ns = {"m": "http://maven.apache.org/POM/4.0.0"}
                resource = pom.find(".//m:execution[m:id='shared-collections']//m:resource", ns)
                root = BACKEND / ("async" if stack == "jpa" else "reactive") / "tweet-service/src/main/java"
                for include in resource.findall("m:includes/m:include", ns):
                    shared.extend(root.glob(include.text))
                archive = work / "service.jar"
                subprocess.run(["docker", "cp", container + ":/app/service.jar", archive], check=True)
            report([archive], execution, [module], out, shared, transformed)
            (out / "functional.json").write_text(json.dumps({"stack": stack, "commit": output("git", "rev-parse", "HEAD"),
                "application_sha256": file_sha(archive), "collections_http": smoke, "storage": storage}, indent=2) + "\n")
    finally:
        subprocess.run([*local, "down", *options], check=True)
        volumes = output("docker", "volume", "ls", "-q", "--filter", "label=com.docker.compose.project=twportable-" + project)
        if volumes:
            subprocess.run(["docker", "volume", "rm", *volumes.splitlines()], check=True)
        directory = Path("testing-results/portable-local") / project
        if directory.exists():
            shutil.rmtree(directory)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_mutually_exclusive_group(required=True)
    modes.add_argument("--adapter", choices=PROFILES)
    modes.add_argument("--collections", choices=COLLECTIONS)
    modes.add_argument("--native-hibernate", choices=("hibernate-stage", "hibernate-mutiny"))
    cli.add_argument("--bundles", type=Path)
    cli.add_argument("--receipt", type=Path)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    if args.adapter:
        adapter(args.adapter, args.out)
    elif args.native_hibernate:
        if args.bundles is None or args.receipt is None:
            cli.error("--native-hibernate requires --bundles and --receipt")
        native_hibernate(args.native_hibernate, args.bundles, args.receipt, args.out)
    else:
        collections(args.collections, args.out)

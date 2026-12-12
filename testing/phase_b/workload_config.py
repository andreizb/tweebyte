"""Prepare launcher inputs for the actual gateway or native service endpoint. Creates files only."""
import argparse
import json
from pathlib import Path
import shutil
import tempfile
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

from catalog import ROOT, workloads
from fixture import stream_hash
from portable import uuid_text

OWNER = {
    "dbread-fanout-user-profile": "user", "throughput-user-summary": "user", "blockio-file-download": "user",
    "cpu-image-preview": "user", "dbwrite-light-follow-create": "interaction", "cacheread-following": "interaction",
}
SOCIAL_PORTS = {"user": 9091, "tweet": 9092, "interaction": 9093}


# The edge checks the first path id of these write routes against the JWT owner claim.
JMETER_OWNERS = {"dbwrite-heavy-tweet-update": "user_id", "dbwrite-light-follow-create": "followedId"}
JMETER_INPUTS = {
    "dbwrite-light-follow-create": ("user_ids_file", "follow-cohort.csv"),
    "dbwrite-heavy-tweet-update": ("tweet_updates_file", "updates.csv"),
    "dbread-heavy-tweet-search": ("search_terms_file", "search.csv"),
}
KEY_INPUTS = {"http-fanout-get-tweet": "tweet-keys.txt", "cacheread-following": "user-keys.txt"}
INPUTS = ("users.csv", "follow-cohort.csv", "updates.csv", "search.csv", "tweet-keys.txt", "user-keys.txt")


def jmeter(source, folder, prefix, authenticated, owner_variable):
    plan = ET.parse(source)
    for parent in plan.iter("hashTree"):
        children = list(parent)
        for idx, sampler in enumerate(children):
            if sampler.tag != "HTTPSamplerProxy":
                continue
            route = sampler.find("stringProp[@name='HTTPSampler.path']")
            route.text = prefix + route.text
            if not authenticated:
                continue
            tree = children[idx + 1]
            if tree.tag != "hashTree":
                raise ValueError("unexpected JMeter sampler layout")
            manager = tree.find("HeaderManager")
            if manager is None:
                manager = ET.SubElement(tree, "HeaderManager", {"guiclass": "HeaderPanel", "testclass": "HeaderManager",
                                                               "testname": "Gateway authentication", "enabled": "true"})
                ET.SubElement(manager, "collectionProp", {"name": "HeaderManager.headers"})
                ET.SubElement(tree, "hashTree")
            headers = manager.find("collectionProp[@name='HeaderManager.headers']")
            header = ET.SubElement(headers, "elementProp", {"name": "Authorization", "elementType": "Header"})
            ET.SubElement(header, "stringProp", {"name": "Header.name"}).text = "Authorization"
            secret = "gateway_token" if owner_variable is None else "gateway_token.${" + owner_variable + "}"
            ET.SubElement(header, "stringProp", {"name": "Header.value"}).text = "Bearer ${__P(" + secret + ",)}"
    for config in plan.iter("requestHeaders"):
        config.text = "false"
    # The non-GUI launcher owns the raw JTL. GUI collectors can write unfiltered
    # samples to a file labeled as steady state, or contend with the CLI writer.
    for collector in plan.iter("ResultCollector"):
        collector.set("enabled", "false")
    plan.write(folder / "plan.jmx", xml_declaration=True, encoding="UTF-8")


def prepare(fixture, dest, endpoint, via_gateway, authenticated):
    url = urlsplit(endpoint)
    if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError("supply an HTTP(S) base address without credentials")
    if not via_gateway and (url.port or url.path.strip("/")):
        raise ValueError("direct mode selects the native service ports; supply only scheme and host")
    if authenticated and not via_gateway:
        raise ValueError("gateway credentials must only be sent to the gateway")
    manifest = json.loads((fixture / "manifest.json").read_text())
    if dest.exists():
        raise FileExistsError(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp) / "configs"
        (stage / "inputs").mkdir(parents=True)
        index = {"format": 1, "fixture_id": manifest["fixture_id"], "engine": manifest["engine"],
                 "fixture_manifest_sha256": stream_hash(fixture / "manifest.json"), "cases": {}}
        for name in INPUTS:
            relative = "inputs/" + name
            shutil.copyfile(fixture / relative, stage / relative)
            if stream_hash(stage / relative) != manifest["sha256"].get(relative):
                raise ValueError("fixture launcher input mismatch: " + relative)
        for case in workloads():
            role = OWNER.get(case["id"], "tweet")
            owner_host = url.hostname
            address = "[" + owner_host + "]" if ":" in owner_host else owner_host
            port = url.port or (443 if url.scheme == "https" else 80) if via_gateway else SOCIAL_PORTS[role]
            prefix = url.path.rstrip("/") + "/" + role + "-service" if via_gateway else ""
            base = f"{url.scheme}://{address}:{port}{prefix}"
            folder = stage / case["id"]
            folder.mkdir(parents=True)
            entry = ROOT / case["entry"]
            row = {"workload": case["id"], "tool": case["tool"], "source": case["entry"],
                   "fixture_id": manifest["fixture_id"], "engine": manifest["engine"],
                   "entry_sha256": stream_hash(entry), "transport": "gateway" if via_gateway else "direct",
                   "role": role, "request_base": base, "operations": case["access"]}
            files = []
            if case["tool"] == "jmeter":
                owner_variable = JMETER_OWNERS.get(case["id"])
                jmeter(entry, folder, prefix, authenticated, owner_variable)
                variable, name = JMETER_INPUTS.get(case["id"], ("user_ids_file", "users.csv"))
                source_input = "../inputs/" + name
                props = {"target_scheme": url.scheme, "target_host": owner_host, "target_port": port,
                         variable: source_input, "jmeter.save.saveservice.output_format": "csv",
                         "jmeter.save.saveservice.print_field_names": "true", "jmeter.save.saveservice.timestamp_format": "ms",
                         "jmeter.save.saveservice.requestHeaders": "false"}
                (folder / "target.properties").write_text("".join(f"{k}={v}\n" for k, v in props.items()))
                if owner_variable:
                    row["gateway_token_owner"] = owner_variable
                required = "gateway_token.<owner-uuid>" if owner_variable else "gateway_token"
                row["required_secret_properties"] = [required] if authenticated else []
                row["plan_sha256"] = stream_hash(folder / "plan.jmx")
                row["launcher"] = ["jmeter", "-n", "-t", "plan.jmx", "-q", "target.properties"]
                if authenticated:
                    row["launcher"] += ["-q", "<gateway-secret.properties>"]
                row["launcher"] += ["-l", "<fresh-results.jtl>", "-j", "<fresh-jmeter.log>"]
                files = ["plan.jmx", "target.properties", source_input]
            else:
                env = {"BASE_URL": base, **case["parameters"]}
                shutil.copyfile(entry, folder / "script.js")
                files.append("script.js")
                if case["id"] in KEY_INPUTS:
                    source_input = "../inputs/" + KEY_INPUTS[case["id"]]
                    env.update(KEYS_FILE=source_input, TOTAL_KEYS=str(manifest["owners"]),
                               HOT_COUNT=str(max(1, manifest["owners"] // 10)), HOT_RATIO="0.90")
                    files.append(source_input)
                if case["id"].startswith("ai-"):
                    env["USER_ID"] = uuid_text(1, 1)
                    row["gateway_token_owner"] = env["USER_ID"]
                if case["id"].startswith("collections-"):
                    row["gateway_token_owner"] = uuid_text(1, 0)
                    env.update(OWNERS=str(manifest["owners"]), WRITERS=str(manifest["writers"]))
                row["environment"] = env
                row["required_secret_environment"] = ["TWEEBYTE_GATEWAY_TOKEN"] if authenticated else []
                row["launcher"] = ["k6", "run", "script.js"]
            row["files_sha256"] = {name: stream_hash(folder / name) for name in files}
            descriptor = folder / "workload.json"
            descriptor.write_text(json.dumps(row, indent=2) + "\n")
            index["cases"][case["id"]] = stream_hash(descriptor)
        (stage / "workloads.json").write_text(json.dumps(index, indent=2) + "\n")
        stage.rename(dest)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--fixture", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--endpoint", required=True)
    cli.add_argument("--route", choices=("gateway", "direct"), required=True)
    cli.add_argument("--authenticated", action="store_true")
    a = cli.parse_args()
    prepare(a.fixture.resolve(), a.out.resolve(), a.endpoint, a.route == "gateway", a.authenticated)

"""Check one service's JFR recording for an isolated application request."""
import argparse
from collections import Counter
import json
from pathlib import Path


def source_jar(event):
    return event["jar"].rstrip("/!").rsplit("/", 1)[-1]


def verify(events, contract):
    layer = contract["entry_layer"]
    owner = contract["entry_owner"]
    if contract["caller"] not in ("platform", "virtual"):
        raise ValueError("the repository caller must be platform or virtual")
    entries = [event for event in events if event["layer"] == layer and event["owner"] == owner]
    if not entries or not set(contract["required_methods"]).issubset({event["method"] for event in entries}):
        raise ValueError("missing a required repository entry")
    virtual = contract["caller"] == "virtual"
    if any(source_jar(event) != contract["entry_jar"] or event["virtual"] != virtual for event in entries):
        raise ValueError("repository implementation or caller differs from the register")
    for event in events:
        if event["layer"] in contract.get("forbidden_layers", ()):
            raise ValueError("unexpected persistence entry " + event["owner"] + "." + event["method"])
        if event["layer"] == "repository-implementation" and (layer != "repository-implementation" or event["owner"] != owner):
            raise ValueError("another repository implementation handled the request")

    producers = tuple(contract["sql_packages"])
    if not producers or any(not prefix.endswith(".") or prefix == "." for prefix in producers):
        raise ValueError("supply the registered SQL provider package prefixes")
    driver = [event for event in events if event["layer"] == "driver"]
    if not driver:
        raise ValueError("the request did not execute a physical statement")
    for event in driver:
        if source_jar(event) != contract["driver_jar"]:
            raise ValueError("a physical statement entered a different driver")
        frames = (event.get("stackTrace") or {}).get("frames", ())
        if not any(frame["method"]["type"]["name"].replace("/", ".").startswith(producers) for frame in frames):
            raise ValueError("a physical statement has no registered SQL provider on its stack")
    return {"caller": contract["caller"], "entry": owner, "methods": dict(Counter(e["method"] for e in entries)),
            "entry_threads": sorted({e["threadName"] for e in entries}), "driver_jar": contract["driver_jar"],
            "physical_calls": len(driver), "driver_threads": sorted({e["threadName"] for e in driver})}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--events", type=Path, required=True)
    cli.add_argument("--contract", type=Path, required=True)
    args = cli.parse_args()
    print(json.dumps(verify(json.loads(args.events.read_text()), json.loads(args.contract.read_text())), indent=2))

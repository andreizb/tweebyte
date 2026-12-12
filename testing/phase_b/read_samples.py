"""Join the HTTP timing, request count and body verdict by physical execution and request ordinal."""
from collections import Counter
import json
import math

from trial_register import quantiles


def read_points(path, trial):
    samples = {}
    dropped = 0
    metrics = {"dropped_iterations", "http_req_duration", "http_reqs", "read_assessments"}
    with path.open() as stream:
        for line in stream:
            point = json.loads(line)
            metric = point.get("metric")
            if point.get("type") != "Point" or metric not in metrics:
                continue
            data = point["data"]
            tags = data["tags"]
            if tags.get("physical_trial_id") != trial["identity"]["physical_trial_id"] or tags.get("scenario") != "reads":
                raise ValueError("metric belongs to another execution or scenario")
            value = data["value"]
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError("invalid duration or count")
            if metric == "dropped_iterations":
                if int(value) != value:
                    raise ValueError("invalid dropped iteration count")
                dropped += int(value)
                continue
            if tags.get("name") != trial["identity"]["workload"] or metric != "read_assessments" and tags.get("method") != "GET":
                raise ValueError("unrelated HTTP or setup traffic entered the read window")
            metadata = data["metadata"]
            ordinal = int(metadata["read_attempt"])
            if str(ordinal) != metadata["read_attempt"] or metadata.get("request_id") != f"{tags['physical_trial_id']}/{ordinal}":
                raise ValueError("request correlation differs from the physical execution and ordinal")
            if not 0 <= ordinal < trial["offered"]:
                raise ValueError("ordinal outside the planned window")
            sample = samples.setdefault(ordinal, {})
            if metric in sample:
                raise ValueError("duplicate observation for one read attempt")
            if metric == "http_req_duration":
                sample[metric] = (int(tags["status"]), value, data["time"], tags.get("error_code", ""))
            elif value != 1:
                raise ValueError("one request and one body assessment are required per attempt")
            elif metric == "read_assessments":
                verdict = tags["outcome"]
                if verdict not in ("read", "http-error", "wrong-body"):
                    raise ValueError("unknown read assessment")
                sample[metric] = verdict
            else:
                sample[metric] = 1
    return samples, dropped


def reconcile(trial, keys, samples, dropped, ledger):
    latencies = {k: [] for k in ("all", "read", "other", "http_error", "wrong_body")}
    errors = set()
    codes = Counter()
    complete = started = unknown = 0
    ledger.writerow(("attempt", "owner", "page", "status", "outcome", "duration_ms", "completed_at", "error_code", "request_id"))
    for ordinal, sample in sorted(samples.items()):
        index = ordinal % len(keys)
        page = ordinal // len(keys) % trial["pages"]
        started += sample.get("http_reqs", 0)
        status, duration, time, error = sample.get("http_req_duration", (None, None, "", ""))
        verdict = sample.get("read_assessments")
        if status is not None:
            codes[status] += 1
            latencies["all"].append(duration)
        if set(sample) != {"http_reqs", "http_req_duration", "read_assessments"} or ((status == 200) != (verdict in ("read", "wrong-body"))):
            verdict = "unmatched"
            unknown += 1
            errors.add("missing or inconsistent HTTP timing, request count or body assessment")
        else:
            complete += 1
        if verdict == "read":
            latencies["read"].append(duration)
        elif duration is not None:
            latencies["other"].append(duration)
            if verdict in ("wrong-body", "http-error"):
                latencies[verdict.replace("-", "_")].append(duration)
        ledger.writerow((ordinal, keys[index]["owner"], page, status, verdict, duration, time, error,
                         f"{trial['identity']['physical_trial_id']}/{ordinal}"))
    good = len(latencies["read"])
    if complete != trial["offered"] or good != complete or dropped or unknown:
        errors.add("scheduled arrivals, confirmed HTTP successes and correctly decoded pages do not reconcile")
    return {"offered": trial["offered"], "started": started, "reads": good, "commits": 0, "conflicts": 0,
            "other": len(samples) - good, "http_errors": len(latencies["http_error"]), "wrong_bodies": len(latencies["wrong_body"]),
            "unmatched": unknown, "dropped": dropped, "missing_samples": trial["offered"] - complete, "status_counts": dict(codes),
            "request_latency_ms": {name: quantiles(values) for name, values in latencies.items()}}, errors

"""Verify that the requested adapter or direct image set belongs to the reviewed dependency freeze."""
import re
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from catalog import ROLES
from register import same_bytes


def verify_integration(plan, images, freeze):
    if plan["arm"] == "A":
        if freeze is not None:
            raise ValueError("the stock target takes its native image register")
        return
    if plan["arm"] not in ("B", "C") or not freeze:
        raise ValueError("a frozen integration build is required for adapter and direct hosts")
    deployment = freeze["comparison_deployment"]
    if any(deployment.get(k) != plan[k] for k in ("arm", "host", "engine")):
        raise ValueError("the integration image register identifies a different arm, host or engine")
    if not re.fullmatch(r"[a-f0-9]{40}", freeze["source_commit"]):
        raise ValueError("missing frozen application revision")
    roles = {"gateway", *ROLES}
    if set(freeze["roles"]) != roles or deployment["images"] != {role: images[role] for role in roles}:
        raise ValueError("the four service images must match the qualification freeze")
    candidate = freeze["published_candidate"]
    release = urlsplit(candidate["release"])
    if (release.scheme != "https" or release.netloc != "github.com" or release.query or release.fragment
            or not re.fullmatch(r"/[^/]+/[^/]+/releases/tag/.+", release.path)
            or not re.fullmatch(r"[a-f0-9]{40}", candidate["commit"])):
        raise ValueError("a versioned GitHub release and exact provider commit are required")
    if plan["arm"] == "B" and (not freeze.get("adapter") or not freeze.get("required_operations")):
        raise ValueError("the adapter freeze requires its name and traced application operations")
    provider, drivers = candidate["coordinates"], candidate["driver_coordinates"][plan["engine"]]
    same_bytes(provider, provider, provider)
    same_bytes(drivers, drivers, drivers)
    for role in ROLES:
        register = freeze["roles"][role]
        if register["role"] != role or register["host"] != plan["host"] or register["engine"] != plan["engine"]:
            raise ValueError(f"{role} uses another host or engine")
        for expected in (provider, drivers):
            actual = {}
            for coordinate in expected:
                # The package register stores the exact physical JAR names in executable and thin packages.
                parts = coordinate.split(":")
                if len(parts) not in (2, 3) or not all(parts):
                    raise ValueError(f"invalid frozen dependency coordinate {coordinate}")
                group, artifact = (re.escape(name) for name in parts[:2])
                version = re.escape(parts[2]) if len(parts) == 3 else r"[0-9].*"
                pattern = re.compile(rf"(?:{group}\.)?{artifact}-{version}\.jar")
                matches = [digest for path, digest in register["libraries"].items() if pattern.fullmatch(PurePosixPath(path).name)]
                if len(matches) != 1:
                    raise ValueError(f"{role} must package exactly one JAR for {coordinate}")
                actual[coordinate] = matches[0]
            same_bytes(expected, actual, expected)

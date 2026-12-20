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
    revision = candidate["commit"]
    published = urlsplit(candidate.get("source_url") or candidate.get("release", ""))
    versioned = (re.fullmatch(r"/[^/]+/[^/]+/releases/tag/.+", published.path)
                 or re.fullmatch(r"/[^/]+/[^/]+/commit/" + re.escape(revision), published.path))
    if (not re.fullmatch(r"[a-f0-9]{40}", revision) or published.scheme != "https"
            or published.netloc != "github.com" or published.query or published.fragment or not versioned):
        raise ValueError("a versioned GitHub release or matching published commit is required")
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
                # Count every version before selecting the pinned one. An older copy can shadow it.
                version = re.escape(parts[2]) if len(parts) == 3 else None
                versions = rf"{version}|[0-9].*" if version else r"[0-9].*"
                pattern = re.compile(rf"(?:{group}\.)?{artifact}-(?P<version>{versions})\.jar")
                matches = [(match["version"], digest) for path, digest in register["libraries"].items()
                           if (match := pattern.fullmatch(PurePosixPath(path).name))]
                if len(matches) != 1 or (version and matches[0][0] != parts[2]):
                    raise ValueError(f"{role} must package exactly one JAR for {coordinate}")
                actual[coordinate] = matches[0][1]
            same_bytes(expected, actual, expected)

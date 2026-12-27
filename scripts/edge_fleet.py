"""Read-only fleet snapshots via local site directories or preconfigured SSH aliases."""

import argparse
import json
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from edge import collector_guard as guard
from edge.deployment import load_site
from edge.recording import persist
from edge.service import status
from evals.fleet_view import render

COMMAND = "python3 -I .local/share/nav2-triage/edge.pyz status"
SSH_ALIAS = r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}"
STATES = (
    "idle",
    "starting",
    "preparing",
    "recording",
    "finalizing",
    "completed",
    "partial",
    "blocked",
    "failed",
    "interrupted",
)
HEALTH = ("recording", "stale", "ended", "degraded", "unavailable")


def registry(path):
    doc = guard.read(path)
    guard.shape(doc, "schema_version devices")
    devices = doc["devices"]
    guard.require(
        doc["schema_version"] == "edge-fleet/v1"
        and isinstance(devices, list)
        and 1 <= len(devices) <= 32,
        "invalid_fleet",
    )
    for d in devices:
        guard.shape(d, "device_id alias package_sha256 policy_sha256")
        guard.require(
            guard.matches(d["alias"], SSH_ALIAS)
            and guard.matches(d["device_id"], guard.ALIAS)
            and all(guard.matches(d[k], guard.DIGEST) for k in ("package_sha256", "policy_sha256")),
            "invalid_registration",
        )
    for key in ("device_id", "alias"):
        guard.require(len({d[key].casefold() for d in devices}) == len(devices), "duplicate_device")
    return devices


def query(alias):
    guard.require(guard.matches(alias, SSH_ALIAS), "invalid_alias")
    proc = subprocess.run(
        [
            "ssh",
            "-nT",
            "-oBatchMode=yes",
            "-oStrictHostKeyChecking=yes",
            "-oConnectTimeout=4",
            "-oForwardAgent=no",
            "-oClearAllForwardings=yes",
            "-oControlMaster=no",
            "-oControlPath=none",
            alias,
            COMMAND,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=8,
        check=True,
    )
    guard.require(len(proc.stdout) <= guard.LIMIT, "oversize")
    return json.loads(
        proc.stdout, object_pairs_hook=guard.unique, parse_constant=guard.invalid_number
    )


def validate(view):
    guard.shape(
        view,
        "schema_version device_id version package_sha256 policy_sha256 model_version distro state advisory job messages scans",
    )
    guard.require(
        view["schema_version"] == "edge-service/v1"
        and view["state"] in STATES
        and view["advisory"] in HEALTH
        and view["distro"] in ("jazzy", "humble")
        and (view["job"] is None or guard.matches(view["job"], guard.DIGEST))
        and all(guard.matches(view[k], guard.DIGEST) for k in ("policy_sha256", "package_sha256"))
        and all(
            guard.matches(view[k], guard.ALIAS) for k in ("device_id", "version", "model_version")
        )
        and all(guard.number(view[k], 0, 2**63 - 1) for k in ("messages", "scans")),
        "bad_status",
    )
    return view


def remote(device):
    entry = {"device_id": device["device_id"], "source": device["alias"]}
    try:
        view = validate(query(device["alias"]))
    except (OSError, subprocess.SubprocessError):
        return {**entry, "result": "unreachable"}
    except (ValueError, TypeError, RecursionError):
        return {**entry, "result": "invalid"}
    if any(view[k] != device[k] for k in ("device_id", "package_sha256", "policy_sha256")):
        return {**entry, "result": "mismatch"}
    return {**entry, "result": "matched", "view": view}


def collect(sites, devices):
    if sites:
        rows = []
        for home in sites:
            site, _ = load_site(home, home / "edge.pyz")
            rows.append(
                {
                    "device_id": site["device_id"],
                    "result": "local",
                    "source": "local",
                    "view": validate(status(home, site)),
                }
            )
        guard.require(len({r["device_id"] for r in rows}) == len(rows), "duplicate_device")
    else:
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(remote, devices))
    return {
        "schema_version": "edge-fleet-snapshot/v1",
        "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "devices": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--local", type=Path, action="append")
    source.add_argument("--registry", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    devices = registry(args.registry) if args.registry else []
    folder = args.output
    folder.mkdir(parents=True, exist_ok=False)
    try:
        while True:
            snapshot = collect(args.local, devices)
            persist(folder, snapshot, "fleet")
            temp = folder / ".index.tmp"
            temp.write_text(render(snapshot, args.watch), encoding="utf8")
            temp.replace(folder / "index.html")
            print(
                snapshot["checked_at"],
                [(r["device_id"], r["result"]) for r in snapshot["devices"]],
                flush=True,
            )
            if not args.watch:
                if any("view" not in r for r in snapshot["devices"]):
                    raise SystemExit(2)
                break
            time.sleep(5)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

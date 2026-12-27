"""Read-only local heartbeat viewer. Run on the recorder host, not on a copied directory."""

import argparse
import json
from pathlib import Path
from time import monotonic_ns, sleep

from edge.collector_guard import read, require


def sample(folder):
    status = read(folder / "status.json")
    view = {
        "capture": status["state"],
        "device_id": status["device_id"],
        "task_sha256": status["task_sha256"],
        "advisory": "unavailable",
    }
    try:
        data = read(folder / "edge-health.json")
    except FileNotFoundError:
        return view
    require(
        data["schema_version"] == "edge-health/v1"
        and data["task_sha256"] == status["task_sha256"]
        and data["device_id"] == status["device_id"],
        "unrelated_heartbeat",
    )
    age = (monotonic_ns() - data["heartbeat_monotonic_ns"]) // 1000000
    if data["capture"] != status["state"]:
        return view
    if data["capture"] == "recording" and not 0 <= age <= 3000:
        view["advisory"] = "stale"
        return view
    state = "recording" if status["state"] == "recording" else "ended"
    return {
        **view,
        "advisory": "degraded" if data["failure"] else state,
        "failure": data["failure"],
        "sensor_age_ms": data["age_ms"],
        "sensors": data["sensors"],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    while True:
        item = sample(args.folder)
        print(json.dumps(item), flush=True)
        if (
            not args.watch
            or item["capture"] in ("completed", "partial", "failed", "blocked")
            or item["advisory"] == "stale"
        ):
            break
        sleep(1)

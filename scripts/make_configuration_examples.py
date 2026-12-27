"""Pair each public synthetic recording with alternative deployment snapshots."""

import json
import shutil
from pathlib import Path

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def build(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for case, variants in {
        "protection": {"protection": "monitor", "conflict": "disabled", "missing": None},
        "stale": {"single": "monitor", "multiple": "multiple"},
    }.items():
        base = EXAMPLES / "incidents"
        shutil.copyfile(base / f"{case}.mcap", target / f"{case}.mcap")
        for name, snapshot in variants.items():
            data = json.loads((base / f"{case}.json").read_bytes())
            data["deployment"] = {
                "config_id": "synthetic-jazzy-v1",
                "parameter_binding": {
                    "schema_version": "nav2-jazzy/v1",
                    "node": "/demo/collision_monitor",
                },
            }
            if case == "stale":
                previous = json.loads((EXAMPLES / "investigation/stale.json").read_bytes())
                for key in ("device", "motion", "investigation"):
                    data["deployment"][key] = previous["deployment"][key]
            if snapshot:
                data["parameters"] = f"{snapshot}.yaml"
            (target / f"{name}.json").write_text(
                json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n"
            )


if __name__ == "__main__":
    build(EXAMPLES / "configuration")

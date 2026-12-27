"""Portable, read-only smoke probe. Synthetic timestamps only. No ROS installation required."""

import argparse
import json
import platform
import sys
from pathlib import Path

from edge.runtime import Budget, Runtime
from edge.sensing import ticks


def probe(path, pin, budget):
    frames = [
        (t, min(t, 1100) + 1 if t < 1700 else t + 1)
        for t in range(0, 4000, 100)
        if not 2300 <= t < 3300
    ]
    with Runtime(budget) as runtime:
        runtime.switch(path, pin)
        session = runtime.begin()
        for tick in ticks(frames, range(0, 4000, 20), 0, 4000, 100):
            session.offer(tick)
        result = runtime.finish()
    return {
        "schema_version": "edge-runtime-probe/v1",
        "machine": platform.machine(),
        "python": platform.python_version(),
        "system": sys.platform,
        "stats": result,
        "alerts": session.alerts,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    stats = probe(args.model, args.sha256, Budget())
    print(json.dumps(stats, indent=2))
    if stats["stats"]["failure"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()

"""Standalone synthetic bench. Never opens ROS, device registrations or sensor files."""

import argparse
import json
import platform
import sys
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns, process_time_ns, sleep
from zipfile import ZipFile

from edge.bench_cases import CASES
from edge.runtime import Budget, Runtime, latency

MS = 1_000_000
BUDGET = Budget(startup_ms=5000)


def trial(case, path, pin, paced):
    stream = case.stream()
    lag = []
    with Runtime(BUDGET) as runtime:
        before = perf_counter_ns()
        runtime.switch(path, pin)
        session = runtime.begin()
        cpu = process_time_ns()
        start = perf_counter_ns()
        for tick in stream:
            due = start + tick.at_ms * MS
            if paced:
                remaining = due - perf_counter_ns()
                if remaining > 0:
                    sleep(remaining / 1e9)
                lag.append(max(0, perf_counter_ns() - due))
            session.offer(tick)
        stats = runtime.finish()
        elapsed = perf_counter_ns() - start
        host_cpu = process_time_ns() - cpu
    # No native PID or absolute clock in the portable result.
    stats.pop("pid")
    return {
        "case": case.name,
        "startup_ns": start - before,
        "elapsed_ns": elapsed,
        "host_cpu_ns": host_cpu,
        "p95_lag_ns": latency(lag),
        "stats": stats,
        "alerts": None
        if stats["failure"]
        else [
            {"kind": kind, "at_ms": at, "reply_ns": received - start}
            for (kind, at), received in zip(session.alerts, session.alert_received_ns, strict=True)
        ],
    }


def run(package, paced):
    results = {"current": [], "candidate": []}
    with TemporaryDirectory() as tmp, ZipFile(package) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        paths = {}
        for name in results:
            path = Path(tmp) / (name + ".json")
            path.write_bytes(archive.read(path.name))
            paths[name] = path
        # Alternate order so the candidate does not always run on a warmer board.
        for i, case in enumerate(CASES):
            for name in list(results)[:: (-1 if i % 2 else 1)]:
                results[name].append(trial(case, paths[name], manifest["models"][name], paced))
    return {
        "schema_version": "edge-bench/v1",
        "package_sha256": sha256(package.read_bytes()).hexdigest(),
        "machine": platform.machine(),
        "system": sys.platform,
        "python": platform.python_version(),
        "mode": "paced" if paced else "burst",
        "budget": asdict(BUDGET),
        "runs": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--burst", action="store_true", help="Unpaced protocol check only")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a new output file")
    result = run(Path(sys.argv[0]), not args.burst)
    data = (json.dumps(result, sort_keys=True, indent=2) + "\n").encode()
    with args.output.open("xb") as out:
        out.write(data)
    print("SHA256", sha256(data).hexdigest(), args.output)
    if any(r["stats"]["failure"] for trials in result["runs"].values() for r in trials):
        raise SystemExit(2)

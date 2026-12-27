"""Explicit operator entry point. Never run a simulation from a web request."""

import argparse
import json
import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

from nav2_triage.adapters.recording.navigation import read_mission
from nav2_triage.application.experiments.navigation import MissionPlan, assess
from nav2_triage.application.inspect import load_document
from nav2_triage.application.ports import InputError
from nav2_triage.interfaces.navigation_report import render

ROOT = Path(__file__).resolve().parents[1]


def write(path, content):
    with path.open("x", encoding="utf-8", newline="\n") as file:
        file.write(content + "\n")


def digest(path):
    with path.open("rb") as file:
        data = file.read(262145)
    if not 0 < len(data) <= 262144:
        raise ValueError("Metadata budget exceeded")
    return sha256(data).hexdigest()


def collect(root):
    plan = load_document(root / "plan.json", MissionPlan)
    folder = root / "capture"
    if "timeout_ms" in json.loads((root / "plan.json").read_bytes()):
        metadata = folder / "environment.json"
        digest(metadata)
        if (
            json.loads(metadata.read_bytes()).get("effective", {}).get("source_timeout")
            != plan.timeout_ms / 1000
        ):
            raise ValueError("Monitor parameter readback mismatch")
    trace, recording = read_mission(folder / "mission.mcap")
    receipt = assess(
        plan,
        trace,
        plan_sha256=digest(root / "plan.json"),
        environment_sha256=digest(folder / "environment.json"),
        params_sha256=digest(folder / "nav2.yaml"),
        recording_sha256=recording,
    )
    return receipt, trace


def verify(root):
    if (root / "failure.json").exists():
        raise ValueError("Incomplete run")
    receipt, _ = collect(root)
    canonical = (receipt.model_dump_json(indent=2) + "\n").encode()
    with (root / "receipt.json").open("rb") as handle:
        if handle.read(len(canonical) + 1) != canonical:
            raise ValueError("Mission receipt mismatch")
    return receipt


def execute(plan, root):
    cmd = [
        "/usr/bin/python3",
        "-IB",
        "scripts/navigation_bench/supervise.py",
        str(root / "capture"),
    ]
    if os.name == "nt":
        cmd = ["wsl.exe", "-d", "Ubuntu-24.04", "--exec", *cmd]
    payload = plan.model_dump_json(include={"freeze_ms", "blackout_ms", "timeout_ms"}).encode()
    subprocess.run(cmd, cwd=ROOT, input=payload, check=True, timeout=150)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", "-o", type=Path)
    mode.add_argument("--verify", type=Path)
    parser.add_argument("--plan", type=Path)
    args = parser.parse_args()
    if args.verify:
        if args.plan:
            parser.error("Verification uses the recorded plan")
        try:
            receipt = verify(args.verify)
        except (InputError, ValueError, OSError) as exc:
            print(f"Evidence rejected: {exc}", file=sys.stderr)
            return 2
        print(f"Verified | {receipt.status} | goal error {receipt.goal_error_m} m")
        return int(receipt.status != "passed")
    root = args.output.resolve()
    try:
        plan = load_document(args.plan, MissionPlan) if args.plan else MissionPlan()
        root.mkdir(parents=True, exist_ok=False)
    except (InputError, OSError) as exc:
        parser.error(str(exc))
    try:
        write(root / "plan.json", plan.model_dump_json(indent=2))
        print(f"Starting isolated navigation | {root}", flush=True)
        execute(plan, root)
        receipt, trace = collect(root)
        if load_document(root / "plan.json", MissionPlan) != plan:
            raise ValueError("Plan changed during execution")
        write(root / "index.html", render(receipt, trace, plan.timeout_ms))
        write(root / "receipt.json", receipt.model_dump_json(indent=2))
        print(f"{receipt.status} | {root / 'index.html'}")
        return int(receipt.status != "passed")
    except (InputError, ValueError, OSError, subprocess.SubprocessError) as exc:
        write(
            root / "failure.json",
            json.dumps({"status": "infra_error", "issue": type(exc).__name__}),
        )
        print(f"Mission failed: {exc}. Inspect {root / 'capture'}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())

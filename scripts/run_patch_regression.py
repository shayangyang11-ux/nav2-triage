"""Operator-run NT-016 regression. Only the byte-pinned bridge profile can run in ROS."""

import argparse
import difflib
import json
import subprocess
import sys
from pathlib import Path

from nav2_triage.adapters.storage.git_project import LocalGit
from nav2_triage.adapters.storage.patches import LocalPatches
from nav2_triage.application.experiments.patch_regression import (
    PatchRegression,
    PatchTrial,
    approved_trial,
    build_schedule,
)
from nav2_triage.application.experiments.repair import adapter_inputs
from nav2_triage.application.experiments.suite import EXIT_CODES
from nav2_triage.application.ports import InputError
from nav2_triage.application.repair_patch import check_location
from nav2_triage.domain.collector import fingerprint
from nav2_triage.interfaces.bench_report import render as dashboard
from nav2_triage.interfaces.repair_patch import render_patch
from nav2_triage.interfaces.simulation import render
from scripts.jazzy_bench.bridge_profile import DIGESTS, PROFILE, trusted_sources
from scripts.run_jazzy import collect, execute, write


def authorize(args):
    sources = trusted_sources()
    if args.demo:
        return PatchTrial(
            mode="fixture_only",
            approval=None,
            before_sha256=DIGESTS["before"],
            after_sha256=DIGESTS["after"],
            timeout_ns=500_000_000,
            age_ns=585_000_000,
            arrivals_ns=(-515_000_000, -215_000_000, -115_000_000, -15_000_000),
        )
    bundle, html, status = LocalPatches().read(args.workspace)
    trial = approved_trial(
        bundle, status, args.repository, args.workspace, LocalGit(), args.expected
    )
    if html != render_patch(bundle):
        raise InputError("patch_report", "Review page differs from the approved preview")
    if (
        bundle.baseline != sources["bridge_before.py"]
        or bundle.candidate != sources["bridge_after.py"]
        or trial.profile != PROFILE
    ):
        raise InputError("unsupported_bridge", "No trusted bench profile for this source pair")
    return trial


def fixture(trial, schedule):
    inputs = adapter_inputs(schedule)
    sources = trusted_sources()
    # Use the actual reviewed content without exposing any project paths to the worker.
    diff = "".join(
        difflib.unified_diff(
            sources["bridge_before.py"].decode().splitlines(True),
            sources["bridge_after.py"].decode().splitlines(True),
            fromfile="a/scan_bridge.py",
            tofile="b/scan_bridge.py",
        )
    )
    return {
        "trial.json": trial.model_dump_json(indent=2),
        "plan.json": schedule.model_dump_json(indent=2),
        "adapter.diff": diff,
        "stimuli.json": json.dumps([item.payload() for item in inputs], indent=2),
    }


def evidence(root, name, content, verify):
    path = root / name
    if verify:
        expected = (content + "\n").encode()
        with path.open("rb") as stream:
            if stream.read(len(expected) + 1) != expected:
                raise InputError("receipt_mismatch", f"Unexpected {name}")
    else:
        write(path, content)


def check_exits(schedule, captures):
    for i in range(len(schedule.trials)):
        with (captures / f"{i}.status.json").open("rb") as f:
            raw = f.read(4097)
        if len(raw) > 4096:
            raise InputError("worker_failed", "Unexpected worker status size")
        status = json.loads(raw)
        if (
            not isinstance(status, dict)
            or set(status) != {"code", "elapsed_ms"}
            or type(status["code"]) is not int
            or status["code"] != 0
            or type(status["elapsed_ms"]) is not int
            or status["elapsed_ms"] < 0
        ):
            raise InputError("worker_failed", "Missing successful process exit")


def evaluate(args, root, trial, verify):
    schedule = build_schedule(trial)
    for name, content in fixture(trial, schedule).items():
        evidence(root, name, content, verify)
    captures = root / "captures"
    if not verify:
        execute(schedule, captures, bridge=True)
    check_exits(schedule, captures)
    index, report, receipt = collect(schedule, captures, bridge_sources=DIGESTS)
    inputs = adapter_inputs(schedule)
    result = PatchRegression(
        trial=trial,
        plan_sha256=fingerprint(schedule),
        paired_stimuli=(fingerprint(inputs[0].stimulus), fingerprint(inputs[6].stimulus)),
        receipt=receipt,
    )
    for name, obj in (
        ("captures/captures.json", index),
        ("review.json", report),
        ("receipt.json", receipt),
    ):
        evidence(root, name, obj.model_dump_json(indent=2), verify)
    if authorize(args) != trial:
        raise InputError("patch_drift", "Review changed during the experiment")
    if not verify:
        write(root / "review.html", render(report))
        write(root / "index.html", dashboard(schedule, report, receipt, patch=trial))
    evidence(root, "regression.json", result.model_dump_json(indent=2), verify)
    return result, report


def process(args, root, trial, verify):
    result, _ = evaluate(args, root, trial, verify)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument(
        "--demo", action="store_true", help="Only the synthetic fixture, no approval"
    )
    target.add_argument("--workspace", type=Path)
    parser.add_argument("--repository", type=Path)
    parser.add_argument("--expected", help="Exact approved review ID")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path)
    mode.add_argument("--verify", type=Path)
    mode.add_argument("--check", action="store_true", help="Check eligibility without starting ROS")
    args = parser.parse_args(argv)
    if (args.demo and (args.expected is not None or args.repository)) or (
        args.workspace and not (args.expected and args.repository)
    ):
        parser.error("Provide --repository and --expected together with --workspace only")
    try:
        trial = authorize(args)
        build_schedule(trial)
        if args.check:
            print(f"not_run | eligible | {trial.mode} | {trial.profile}")
            return 0
        root = (args.output or args.verify).resolve()
        if args.output:
            if args.workspace:
                check_location(root, args.repository)
                check_location(root, args.workspace)
            root.mkdir(parents=True, exist_ok=False)
        elif (root / "failure.json").exists():
            print("infra_error | run did not complete", file=sys.stderr)
            return 3
        elif not (root / "regression.json").is_file():
            print("not_run | no sealed regression result", file=sys.stderr)
            return 2
    except (InputError, ValueError, OSError) as exc:
        print(f"not_run | {exc}", file=sys.stderr)
        return 2
    try:
        result = process(args, root, trial, bool(args.verify))
    except (
        InputError,
        ValueError,
        TypeError,
        KeyError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        if args.verify:
            print(f"evidence_rejected | {exc}", file=sys.stderr)
            return 2
        code = exc.code if isinstance(exc, InputError) else type(exc).__name__
        write(root / "failure.json", json.dumps({"status": "infra_error", "issue": code}))
        print(f"infra_error | {code} | {exc}", file=sys.stderr)
        return 3
    print(f"{trial.mode} | {result.receipt.status} | 12 trials | {root / 'index.html'}")
    return EXIT_CODES[result.receipt.status]


if __name__ == "__main__":
    raise SystemExit(main())

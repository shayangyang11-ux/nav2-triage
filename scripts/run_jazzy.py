"""Operator-only Jazzy / Gazebo bench. Host code owns all verdicts."""

import argparse
import difflib
import json
import os
import subprocess
import sys
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path

from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.experiments.bench import MotionTrace, check_motion
from nav2_triage.application.experiments.repair import adapter_inputs, check_adapters, repair_plan
from nav2_triage.application.experiments.simulation import Capture, CaptureIndex, plan
from nav2_triage.application.experiments.simulation_review import review
from nav2_triage.application.experiments.suite import EXIT_CODES, TimingSuite
from nav2_triage.application.inspect import load_document
from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import ProjectDiff
from nav2_triage.domain.collector import fingerprint
from nav2_triage.interfaces.bench_report import render as dashboard
from nav2_triage.interfaces.simulation import render

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "scripts/jazzy_bench"
_PRE_GATE_SUPERVISOR = "be030b5ccf42ed4fad87867b60f123dc0ff2075673553118e18677cc9e664089"

# The previous batch fixture used these three files before bridge support.
# Only the complete old set is valid, and never for the ROS bridge profile.
_BATCH_V1 = {
    "supervise.py": "8bd936082eeff186f57e3d177109b314bfad271f39e0da5f8dbde38581dc9cec",
    "worker.py": "0146eb7fcf0d02dacc8c667d17b4076ece8650f77816501ffe2462b747d25450",
    "monitor.py": "91014e3c589e8b89812daef3ba1adbfdb57812584482806f2900bf458488ae32",
}


def is_repair(schedule):
    return any(t.arm == "obstacle" for t in schedule.trials)


def fixture_files(schedule):
    before, after = [
        (BENCH / f"adapter_{name}.py").read_text("utf8") for name in ("before", "after")
    ]
    patch = "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile="a/scan_adapter.py",
            tofile="b/scan_adapter.py",
        )
    )
    return {
        "adapter.diff": patch,
        "stimuli.json": json.dumps([v.payload() for v in adapter_inputs(schedule)], indent=2),
    }


def write(path, body):
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(body + "\n")


def execute(schedule, folder, *, bridge=False, version=None):
    linux = ["/usr/bin/python3", "-IB", "scripts/jazzy_bench/supervise.py", str(folder)]
    if bridge:
        linux.append("--bridge")
        if version:
            linux.append(version)
    if os.name == "nt":
        linux = ["wsl.exe", "-d", "Ubuntu-24.04", "--exec", *linux]
    # No expected verdict, case names, topic overrides or file paths in worker input.
    inputs = (
        [v.payload() for v in adapter_inputs(schedule)]
        if is_repair(schedule)
        else [t.model_dump(mode="json", include={"timing", "probes_ns"}) for t in schedule.trials]
    )
    subprocess.run(
        linux,
        input=json.dumps(inputs).encode(),
        cwd=ROOT,
        check=True,
        timeout=60 + 50 * len(inputs),
    )


def match_adapter(report_path, sources):
    with report_path.open("rb") as stream:
        raw = stream.read(8 * 1024 * 1024 + 1)
    if len(raw) > 8 * 1024 * 1024:
        raise InputError("report_budget", "Project report exceeds 8 MiB")
    try:
        report = ProjectDiff.model_validate_json(raw)
    except ValueError as exc:
        raise InputError("invalid_report", "Invalid project-diff JSON") from exc
    matches = [
        item
        for item in report.sources
        if item.status == "changed"
        and item.base_sha256 == sources["before"]
        and item.candidate_sha256 == sources["after"]
    ]
    if len(matches) != 1:
        raise InputError("source_mismatch", "Expected one matching pair of adapter digests")


def collect(schedule, folder, *, project_report=None, bridge_sources=None, version_gate=False):
    with (folder / "environment.json").open("rb") as stream:
        env = stream.read(65537)
    if len(env) > 65536:
        raise ValueError("Environment record exceeds size budget")
    metadata = json.loads(env)
    traces = tuple(
        load_document(folder / f"trial-{i}.json", MotionTrace) for i in range(len(schedule.trials))
    )
    if is_repair(schedule):
        files = (
            "supervise.py",
            "launch.sh",
            "worker.py",
            "physics.py",
            "monitor.py",
            "world.sdf",
            "adapter_before.py",
            "adapter_after.py",
        )
        digests = {name: sha256((BENCH / name).read_bytes()).hexdigest() for name in files}
        sources = {name: digests[f"adapter_{name}.py"] for name in ("before", "after")}
        if bridge_sources is not None:
            for name in ("bridge_profile.py", "bridge_relay.py"):
                digests[name] = sha256((BENCH / name).read_bytes()).hexdigest()
            sources = bridge_sources
            digests.update({f"bridge_{key}.py": value for key, value in sources.items()})
        if version_gate:
            if bridge_sources is None:
                raise InputError("missing_version", "Expected a registered source pair")
            digests["bridge_versions.py"] = sha256(
                (BENCH / "bridge_versions.py").read_bytes()
            ).hexdigest()
        legacy_batch = bridge_sources is None and metadata["source"] == (digests | _BATCH_V1)
        archived = not version_gate and metadata["source"] == (
            digests | {"supervise.py": _PRE_GATE_SUPERVISOR}
        )
        if metadata["source"] != digests and not legacy_batch and not archived:
            raise InputError("adapter_mismatch", "Runner source does not match fixture")
        check_adapters(schedule, traces, sources)
        if project_report:
            match_adapter(project_report, sources)
        expected_files = fixture_files(schedule) if bridge_sources is None else {}
        for name, text in expected_files.items():
            with (folder.parent / name).open("rb") as stream:
                expected = (text + "\n").encode()
                if stream.read(len(expected) + 1) != expected:
                    raise InputError("fixture_mismatch", f"Unexpected {name}")
    elif any(t.adapter is not None for t in traces):
        raise InputError("unexpected_adapter", "Unexpected adapter execution")
    captures = []
    for i, (trial, trace) in enumerate(zip(schedule.trials, traces, strict=True)):
        if trace.topics != traces[0].topics:
            raise InputError("channel_changed", "Inconsistent bench channels")
        clip = folder / f"trial-{i}.mcap"
        if not 0 < clip.stat().st_size <= 16 * 1024 * 1024:
            raise InputError("capture_budget", "Unexpected recording size")
        captures.append(
            Capture(
                case=trial.case,
                arm=trial.arm,
                recording=clip.name,
                recording_sha256=sha256(clip.read_bytes()).hexdigest(),
                shift_ns="0",
                timeout_ns=trial.timing.timeout_ns,
            )
        )
    index = CaptureIndex(
        schema_version="scan-captures/v1",
        plan_sha256=fingerprint(schedule),
        origin="external_simulation",
        clock="simulation",
        simulator=metadata["gazebo"],
        nav2=metadata["nav2"],
        environment_sha256=sha256(env).hexdigest(),
        topics=traces[0].topics,
        captures=tuple(captures),
    )
    result = review(schedule, index, folder, McapReader(), version_gate=version_gate)
    receipt = check_motion(schedule, result, traces)
    return index, result, receipt


def verified_batch(root, *, repair=False, project_report=None):
    if project_report and not repair:
        raise InputError("invalid_mode", "Project comparisons require adapter repair mode")
    suite = load_document(root / "suite.json", TimingSuite)
    schedule = repair_plan(suite) if repair else plan(suite)
    folder = root / "captures"
    index, result, receipt = collect(schedule, folder, project_report=project_report)
    for path, document in (
        (root / "plan.json", schedule),
        (folder / "captures.json", index),
        (root / "review.json", result),
        (root / "receipt.json", receipt),
    ):
        with path.open("rb") as stream:
            if (
                stream.read(8 * 1024 * 1024 + 1)
                != (document.model_dump_json(indent=2) + "\n").encode()
            ):
                raise InputError("receipt_mismatch", f"Inconsistent evidence: {path.name}")
    return schedule, index, receipt


def verify(root, *, repair=False, project_report=None):
    return verified_batch(root, repair=repair, project_report=project_report)[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", type=Path, default=ROOT / "examples/regression/scans.json")
    parser.add_argument(
        "--adapter-repair",
        action="store_true",
        help="Compare the two built-in stamp adapters and protection controls",
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--output", "-o", type=Path)
    action.add_argument("--verify", type=Path, help="Reinspect an existing run without ROS or WSL")
    parser.add_argument(
        "--project-report",
        type=Path,
        help="Match both adapter hashes to project-diff JSON during verification",
    )
    args = parser.parse_args()
    if args.project_report and not (args.verify and args.adapter_repair):
        parser.error("--project-report requires --verify and --adapter-repair")
    if args.verify:
        try:
            receipt = verify(
                args.verify, repair=args.adapter_repair, project_report=args.project_report
            )
        except (InputError, OSError, TypeError, ValueError, KeyError) as exc:
            print(f"Evidence rejected: {exc}", file=sys.stderr)
            return 2
        print(f"Evidence verified | {receipt.status} | {len(receipt.motion_sha256)} trials")
        if args.project_report:
            print("Adapter digests match the report. Other files and deployment are not verified.")
        return EXIT_CODES[receipt.status]
    root = args.output.resolve()
    if root.exists():
        parser.error("Choose a new output folder")
    try:
        suite = load_document(args.suite, TimingSuite)
        schedule = repair_plan(suite) if args.adapter_repair else plan(suite)
    except InputError as exc:
        print(exc.code, str(exc), file=sys.stderr)
        return 2
    root.mkdir(parents=True, exist_ok=False)
    captures = root / "captures"
    try:
        write(root / "suite.json", suite.model_dump_json())
        write(root / "plan.json", schedule.model_dump_json(indent=2))
        if args.adapter_repair:
            for name, text in fixture_files(schedule).items():
                write(root / name, text)
        execute(schedule, captures)
        index, report, receipt = collect(schedule, captures)
        write(captures / "captures.json", index.model_dump_json(indent=2))
        write(root / "review.json", report.model_dump_json(indent=2))
        write(root / "review.html", render(report))
        write(root / "index.html", dashboard(schedule, report, receipt))
        write(root / "receipt.json", receipt.model_dump_json(indent=2))
        print(f"Nav2 Triage {version('nav2-triage')} | {receipt.status} | {root / 'index.html'}")
        return EXIT_CODES[receipt.status]
    except (InputError, ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        code = exc.code if isinstance(exc, InputError) else type(exc).__name__
        write(root / "failure.json", json.dumps({"status": "infra_error", "issue": code}))
        print(f"Bench failed ({code}): {exc}. Inspect {captures}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())

"""EA-003: offline rule and classifier comparison on the same verified missions."""

import argparse
import json
import re
from contextlib import ExitStack
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from edge.linear import LinearDetector, Model
from evals.edge_clips import artifact
from evals.edge_retention import POLL_MS, Limits
from evals.edge_shadow import compare, metrics, probes
from evals.shadow_view import render
from nav2_triage.domain.retention import WindowConfig
from scripts.evaluate_edge import ROOT, recordings_with_odometry
from scripts.retain_edge import DEFAULT, unpack_demo

REFERENCE = ROOT / "examples/edge/logit-v1.json"
PIN = "fb9ef0d6f7231ef0f4d3be7dade8601ce1f72f30659f2331602b3400cfe39094"


def encode(value):
    return (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def directory(folder, verify):
    if verify:
        if not folder.is_dir() or folder.is_symlink() or folder.is_junction():
            raise ValueError("Expected local comparison directory")
    else:
        folder.mkdir(exist_ok=False, parents=True)


def run(workspaces, folder, model_path=REFERENCE, pin=PIN, *, verify=False):
    if not 1 <= len(workspaces) <= 16 or not re.fullmatch("[a-f0-9]{64}", pin):
        raise ValueError("Invalid campaign count or model pin")
    try:
        model = Model.load(model_path, pin)
    except (ValueError, OSError, RecursionError):
        model = None
    config = WindowConfig.model_validate_json(DEFAULT.read_bytes())
    limits = Limits()
    directory(folder, verify)
    results = []
    profiles = []
    seen = set()
    for workspace in workspaces:
        for recording, odometry in recordings_with_odometry(workspace):
            digest = recording[0]["recording_sha256"]
            if digest in seen:
                raise ValueError("Duplicate recording")
            seen.add(digest)
            target = folder / f"recording-{len(results) + 1:02d}"
            directory(target, verify)
            row, performance = compare(
                recording,
                odometry,
                (lambda: LinearDetector(model)) if model else None,
                config,
                limits,
                target,
                verify,
                profile=not verify,
            )
            expected = {"rules", "candidate"} if row["candidate"] else {"rules"}
            if {p.name for p in target.iterdir()} != expected:
                raise ValueError("Unexpected detector results")
            results.append(row)
            profiles.append(performance)
    if not results or {p.name for p in folder.glob("recording-*")} != {
        f"recording-{i + 1:02d}" for i in range(len(results))
    }:
        raise ValueError("Unexpected trial set")
    failures = sum(r["fallback"] is not None for r in results)
    summary = {
        "rules": metrics([r["rules"] for r in results]),
        "candidate": None if failures else metrics([r["candidate"] for r in results]),
        "fallback_recordings": failures,
    }
    report = {
        "schema_version": "edge-shadow/v1",
        "scope": "offline_corridor_diff_drive",
        "authoritative": "rules",
        "signals": ["/scan", "/odom"],
        "clock": "simulation_ms",
        "model": {
            "expected_sha256": pin,
            "version": model.version if model else None,
            "loaded": model is not None,
        },
        "limits": asdict(limits),
        "poll_ms": POLL_MS,
        "config": config.model_dump(mode="json"),
        "summary": summary,
        "sources": {
            name: sha256((ROOT / name).read_bytes()).hexdigest()
            for name in (
                "edge/timing.py",
                "edge/sensing.py",
                "edge/linear.py",
                "edge/episodes.py",
                "evals/edge_shadow.py",
                "evals/edge_retention.py",
                "evals/edge_clips.py",
                "scripts/evaluate_edge.py",
                "scripts/compare_edge.py",
            )
        },
        "trials": results,
        "synthetic_probes": probes(config, model if not failures else None),
    }
    if not verify:
        artifact(
            folder / "performance.json",
            encode({"scope": "host_detector_step", "trials": profiles}),
            False,
        )
    artifact(folder / "index.html", render(report).encode(), verify)
    artifact(folder / "evaluation.json", encode(report), verify)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspaces", nargs="*", type=Path)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--sha256")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path)
    mode.add_argument("--verify", type=Path)
    args = parser.parse_args()
    if args.demo == bool(args.workspaces) or (args.model is None) != (args.sha256 is None):
        parser.error("Use --demo or workspaces. A custom --model requires --sha256.")
    with ExitStack() as stack:
        if args.demo:
            root = Path(stack.enter_context(TemporaryDirectory()))
            unpack_demo(root)
            args.workspaces = [root]
        report = run(
            args.workspaces,
            args.output or args.verify,
            args.model or REFERENCE,
            PIN if args.sha256 is None else args.sha256,
            verify=bool(args.verify),
        )
        print(json.dumps(report["summary"], indent=2))
        if report["summary"]["fallback_recordings"]:
            parser.exit(2, "Candidate unavailable. Rule evidence retained.\n")


if __name__ == "__main__":
    main()

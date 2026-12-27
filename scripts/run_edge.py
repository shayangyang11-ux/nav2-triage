"""Exercise isolated advisory inference alongside the EA-002 rule evidence path."""

import argparse
import json
import platform
from contextlib import ExitStack
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from edge.runtime import Budget, Runtime


class Shadow:
    def __init__(self, runtime):
        self.runtime = runtime
        self.rows = []

    def begin(self):
        return self.runtime.begin()

    def complete(self, session, digest):
        stats = self.runtime.finish()
        self.rows.append(
            {
                "recording_sha256": digest,
                "stats": stats,
                "alerts": [{"kind": kind, "at_ms": at} for kind, at in session.alerts]
                if not stats["failure"]
                else None,
            }
        )


def run(workspaces, folder, model_path, pin, *, budget=None, workbench=False):
    # Keep spawned interpreters free of workstation libraries.
    from evals.edge_clips import artifact
    from evals.edge_retention import Limits
    from evals.runtime_view import render
    from nav2_triage.domain.retention import WindowConfig
    from scripts.retain_edge import DEFAULT
    from scripts.retain_edge import run as retain

    if budget is None:
        budget = Budget()
    config = WindowConfig.model_validate_json(DEFAULT.read_bytes())
    with Runtime(budget) as runtime:
        try:
            runtime.switch(model_path, pin)
        except (OSError, ValueError, RecursionError):
            pass  # Unavailable model is an explicit degraded state on every session.
        shadow = Shadow(runtime)
        evidence = retain(workspaces, config, Limits(), folder, workbench=workbench, shadow=shadow)
    rows = shadow.rows
    report = {
        "schema_version": "edge-runtime/v1",
        "scope": "offline_burst",
        "authoritative": "rules",
        "machine": platform.machine(),
        "system": platform.system(),
        "python": platform.python_version(),
        "budget": asdict(budget),
        "expected_model_sha256": pin,
        "evaluation_sha256": sha256((folder / "evaluation.json").read_bytes()).hexdigest(),
        "rules": evidence["summary"],
        "sessions": rows,
        "failed": sum(r["stats"]["failure"] is not None for r in rows),
    }
    artifact(folder / "runtime.html", render(report).encode(), False)
    artifact(
        folder / "runtime.json",
        (json.dumps(report, indent=2, sort_keys=True) + "\n").encode(),
        False,
    )
    return report


def main():
    from scripts.compare_edge import PIN, REFERENCE
    from scripts.retain_edge import unpack_demo

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspaces", nargs="*", type=Path)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--workbench", action="store_true")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--sha256")
    parser.add_argument("--queue-size", type=int, default=Budget.queue_size)
    parser.add_argument("--deadline-ms", type=int, default=Budget.deadline_ms)
    parser.add_argument("--cooldown-ms", type=int, default=Budget.cooldown_ms)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.demo == bool(args.workspaces) or (args.model is None) != (args.sha256 is None):
        parser.error("Select --demo or workspaces. A custom model requires --sha256.")
    try:
        budget = Budget(
            queue_size=args.queue_size, deadline_ms=args.deadline_ms, cooldown_ms=args.cooldown_ms
        )
    except ValueError as exc:
        parser.error(str(exc))
    with ExitStack() as stack:
        if args.demo:
            root = Path(stack.enter_context(TemporaryDirectory()))
            unpack_demo(root)
            args.workspaces = [root]
        report = run(
            args.workspaces,
            args.output,
            args.model or REFERENCE,
            PIN if args.sha256 is None else args.sha256,
            budget=budget,
            workbench=args.workbench,
        )
    print(json.dumps({"rules": report["rules"], "failed": report["failed"]}, indent=2))
    if report["failed"]:
        parser.exit(2, "Advisory inference degraded. Rule evidence retained.\n")


if __name__ == "__main__":
    main()

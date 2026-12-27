"""CLI for repeatable local evaluation."""

import argparse
from pathlib import Path

from nav2_triage.application.ports import InputError

from .runner import evaluate
from .view import render


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", required=True, type=Path, help="New directory, never overwritten"
    )
    parser.add_argument("--shifted", action="store_true", help="Use clock and namespace variants")
    parser.add_argument(
        "--runtime-repeats",
        type=int,
        choices=range(1, 11),
        help="Paired offline repeats with --followups (default 3)",
    )
    parser.add_argument(
        "--followups", action="store_true", help="Also check NT-011 public fixtures"
    )
    parser.add_argument(
        "--cloud", action="append", type=Path, help="Import an existing cloud JSON report offline"
    )
    args = parser.parse_args()
    if args.runtime_repeats and not args.followups:
        parser.error("--runtime-repeats requires --followups")
    try:
        result = evaluate(
            args.output,
            shifted=args.shifted,
            archives=args.cloud,
            followups=args.followups,
            repeats=args.runtime_repeats or 3,
        )
        (args.output / "index.html").write_text(render(result), encoding="utf-8")
    except (InputError, OSError, ValueError) as exc:
        parser.error(str(exc))
    for name, group in result["groups"].items():
        s = group["summary"]
        print(
            f"{name}: {s['correct']}/{s['total']} correct, {s['failures']} failed, {s['refusals']} refused, {s['cancelled']} cancelled"
        )
    if args.followups:
        items = result["followups"]
        print(f"follow-ups: {sum(r['correct'] for r in items)}/{len(items)} correct")
        items = result["configuration"]
        print(f"configuration: {sum(r['correct'] for r in items)}/{len(items)} correct")
        items = result["transforms"]
        print(f"transforms: {sum(r['correct'] for r in items)}/{len(items)} correct")
        items = result["planning"]
        print(f"planning: {sum(r['correct'] for r in items)}/{len(items)} correct")
        audit = result["runtime"]
        print(
            f"runtime: {audit['equivalent']}/{audit['guided']['total']} equivalent, fixed={audit['fixed']['correct']}, guided={audit['guided']['correct']}"
        )
    print("Local gate:", "PASS" if result["passed"] else "FAIL")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Compare timestamp-policy investigations on P2-G. Network is opt-in."""

import argparse
from pathlib import Path

from evals.deployment.cases import load
from evals.deployment.flash import campaign, disclosure
from evals.deployment.score import compare
from evals.edge_clips import artifact
from scripts.compare_edge import directory, encode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bench", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--verify", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true")
    mode.add_argument("--live", metavar="APPROVAL")
    mode.add_argument("--record", type=Path)
    args = parser.parse_args()
    if args.preview == (args.output is not None) or (
        args.verify and (args.preview or args.live is not None)
    ):
        parser.error("Use --output except for --preview. Verification is offline only.")
    try:
        sample, cases = load(args.bench)
        if args.preview:
            details = disclosure(sample, cases)
            details.pop("requests")
            print(encode(details).decode())
            return 0
        if args.live is not None:
            rows = campaign(sample, cases, args.output, approval=args.live)
            print([(r["status"], r["reason"], r["calls"]) for r in rows])
            return int(len(rows) != len(cases) or any(r["status"] != "completed" for r in rows))
        from evals.deployment.view import render

        live = campaign(sample, cases, args.record) if args.record else None
        report = compare(sample, cases, live)
        directory(args.output, args.verify)
        artifact(args.output / "audit.json", encode(report), args.verify)
        artifact(args.output / "index.html", render(report).encode(), args.verify)
        for name, policy in report["policies"].items():
            print(name, policy["summary"])
        return 0
    except (ValueError, OSError, RecursionError, KeyError) as exc:
        parser.error("Campaign failed" if args.live is not None else str(exc))


if __name__ == "__main__":
    raise SystemExit(main())

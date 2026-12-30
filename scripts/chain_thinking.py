"""P3-G: preview an exact batch, explicitly dispatch once, or grade without network."""

import argparse
import json
from pathlib import Path

from evals.chain.thinking import disclosure, run_live, schedule
from evals.chain.thinking_report import compare, render
from evals.edge_clips import artifact
from scripts.compare_edge import directory, encode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", choices=("single", "paired"), default="single")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preview", action="store_true")
    mode.add_argument("--live", metavar="APPROVAL")
    mode.add_argument("--record", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.verify and args.record is None:
        parser.error("Verification requires offline receipts")
    if args.preview:
        print(
            encode(
                dict(
                    manifest=disclosure(args.scope),
                    payloads=[json.loads(raw) for _, _, raw in schedule(args.scope)],
                )
            ).decode()
        )
        return 0
    if not args.output:
        parser.error("--output required")
    if args.live is not None:
        run_live(args.output, args.scope, args.live)
        return 0
    report = compare(args.record, args.scope)
    directory(args.output, args.verify)
    artifact(args.output / "report.json", encode(report), args.verify)
    artifact(args.output / "report.md", render(report), args.verify)
    print(report["summary"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

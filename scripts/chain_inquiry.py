"""P3-F. Compare command-chain policies or investigate a read-only deployment folder."""

import argparse
import json
from pathlib import Path

from evals.chain.audit import ARCHIVE, benchmark
from evals.chain.inquiry import Rules, investigate
from evals.chain.report import render
from evals.chain.session import Session, review, stdio
from evals.chain.snapshot import load_snapshot
from evals.edge_clips import artifact
from scripts.compare_edge import directory, encode


def run(output, *, archive=ARCHIVE, snapshot=None, exchange=None):
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    if snapshot is not None:
        model = Rules() if exchange is None else Session(exchange)
        result = investigate(load_snapshot(snapshot), model)
        result["proposed"] = result["claim"]
        result["claim"] = review(result)
        result["method"] = model.model_id
    else:
        if exchange is not None:
            raise ValueError("Session requires a snapshot")
        result = benchmark(archive)
    directory(output, False)
    artifact(output / "report.json", encode(result), False)
    artifact(output / "report.md", render(result), False)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--archive", type=Path, default=ARCHIVE)
    group.add_argument("--snapshot", type=Path)
    parser.add_argument("--stdio", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.stdio and not args.snapshot:
        parser.error("--stdio requires --snapshot")
    result = run(
        args.output,
        archive=args.archive,
        snapshot=args.snapshot,
        exchange=stdio if args.stdio else None,
    )
    if args.snapshot:
        print(
            json.dumps(dict(status=result["status"], final=result["claim"], order=result["order"]))
        )
        return int(result["status"] != "completed" or result["proposed"] != result["claim"])
    for name, policy in result["policies"].items():
        print(name, policy["lab_passed"], policy["handoff_passed"], policy["lab_reads"])
    return int(
        any(
            not row["passed"]
            for policy in result["policies"].values()
            for row in policy["rows"].values()
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())

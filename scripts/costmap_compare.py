"""Score frozen K7 tests offline, without contacting any model or editing plans."""

import argparse
import json
from pathlib import Path

from evals.edge_clips import artifact
from evals.p3.program import ROOT
from evals.p3.score import compare
from evals.p3.view import render
from nav2_triage.adapters.models.disclosure import unique
from scripts.compare_edge import directory, encode


def run(plans, bench, output, verify=False):
    with plans.open("rb") as f:
        raw = f.read(32769)
    if len(raw) > 32768:
        raise ValueError("Oversize plan bundle")
    frozen = json.loads(raw, object_pairs_hook=unique)
    if (
        not isinstance(frozen, dict)
        or not frozen
        or not set(frozen)
        <= {
            "enhanced",
            "general",
            "investigator",
            "upstream_projection",
        }
    ):
        raise ValueError("Unexpected policy")
    report = compare(frozen, bench)
    directory(output, verify)
    artifact(output / "comparison.json", encode(report), verify)
    artifact(output / "index.html", render(frozen, report).encode(), verify)
    for name, row in report["policies"].items():
        print(name, row["passed"], row.get("rejected_repeats"))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plans", type=Path)
    parser.add_argument("--bench", type=Path, default=ROOT / "k7")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--require", help="Exit nonzero if this design is missing or fails")
    args = parser.parse_args()
    report = run(args.plans, args.bench, args.output, args.verify)
    if args.require is not None and not report["policies"].get(args.require, {}).get("passed"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

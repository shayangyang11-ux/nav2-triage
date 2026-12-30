"""P3-E: freeze anonymous proposals separately from offline scoring and test export."""

import argparse
import json
from pathlib import Path

from evals.edge_clips import artifact
from evals.limiter.inputs import DOMAINS, ROOT
from evals.limiter.planner import SECTIONS, campaign, disclosure, payload
from scripts.compare_edge import directory, encode


def compare(output, record=None, archive=ROOT / "archive", verify=False):
    from evals.limiter.export import markdown, regression
    from evals.limiter.score import compare as evaluate

    plans = campaign(record) if record else None
    report = evaluate(plans, archive)
    directory(output, verify)
    artifact(output / "report.json", encode(report), verify)
    artifact(output / "report.md", markdown(report), verify)
    for case, result in report["cases"].items():
        artifact(output / f"{case}.cpp", regression(case, result), verify)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--preview", action="store_true")
    modes.add_argument("--live", metavar="APPROVAL")
    modes.add_argument("--record", type=Path)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--resume", action="store_true", help="Only dispatch unstarted cases")
    args = parser.parse_args()
    if args.resume and args.live is None:
        parser.error("--resume requires --live and existing receipts")
    if args.preview:
        print(
            encode(
                dict(disclosure(), payloads=[json.loads(payload(k, SECTIONS)) for k in DOMAINS])
            ).decode()
        )
        return 0
    if not args.output:
        parser.error("--output required")
    if args.live is not None:
        if args.verify or args.archive:
            parser.error("Scoring and verification are offline only")
        plans = campaign(args.output, args.live, resume=args.resume)
        for case, p in plans.items():
            print(case, p["status"], p["reason"], p["reads"], p["calls"], p["usage"])
        return int(plans.keys() != DOMAINS.keys() or any(not p["runs"] for p in plans.values()))
    report = compare(args.output, args.record, args.archive or ROOT / "archive", args.verify)
    for case, result in report["cases"].items():
        print(case, {k: v.get("unavailable", v["first"]) for k, v in result["strategies"].items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

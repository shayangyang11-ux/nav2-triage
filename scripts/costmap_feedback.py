"""P3-D. Live mode freezes revisions only. Scoring always replays offline."""

import argparse
import json
from pathlib import Path

from evals.edge_clips import artifact
from evals.p3.feedback.evidence import observe, seeds
from evals.p3.feedback.revise import ORDER, body, campaign, disclosure
from evals.p3.program import ROOT
from scripts.compare_edge import directory, encode


def review(source, bench, target, verify=False):
    from evals.p3.feedback.judge import compare
    from evals.p3.feedback.view import render

    histories = campaign(source)
    result = compare(histories, bench)
    directory(target, verify)
    artifact(target / "comparison.json", encode(result), verify)
    artifact(target / "index.html", render(result, histories).encode(), verify)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    task = parser.add_mutually_exclusive_group(required=True)
    task.add_argument("--preview", action="store_true")
    task.add_argument("--live", metavar="APPROVAL")
    task.add_argument("--record", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--bench", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if not args.record and (args.verify or args.bench):
        parser.error("Only offline replay supports --verify and --bench")
    if args.preview:
        manifest = disclosure()
        examples = [
            json.loads(body(k, seeds()[k], observe(seeds()[k], manifest["counts"]) if on else None))
            for k, on in ORDER
        ]
        print(json.dumps(dict(**manifest, examples=examples), ensure_ascii=False, indent=2))
        return 0
    if not args.output:
        parser.error("--output required")
    if args.live is not None:
        histories = campaign(args.output, args.live)
        for name, turns in histories.items():
            print(name, [(t["status"], t["reason"], t["usage"]) for t in turns])
        return int(
            len(histories) != len(ORDER)
            or any(not t["runs"] for rows in histories.values() for t in rows)
        )
    result = review(args.record, args.bench or ROOT / "repeat", args.output, args.verify)
    for label, row in result["policies"].items():
        print(label, [a["score"]["passed"] for a in row["attempts"]])
    print("feedback - retry", result["feedback_minus_retry"], "rules", result["rules"]["passed"])
    return int(not all(r["complete"] for r in result["policies"].values()))


if __name__ == "__main__":
    raise SystemExit(main())

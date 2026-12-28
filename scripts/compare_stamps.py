"""Compare active investigations without a network connection or device."""

import argparse
from pathlib import Path

from evals.edge_clips import artifact
from evals.stamp_cases import examples, external
from evals.stamp_compare import evaluate
from evals.stamp_view import render
from nav2_triage.application.ports import InputError
from scripts.compare_edge import directory, encode
from scripts.run_stamp_model import campaign


def compare(folder, *, observations=None, repository=None, record=None, verify=False):
    if (observations is None) != (repository is None) or (observations and record):
        raise ValueError("Choose a local capture and Git tree or the demo archive")
    panels = [external(observations, repository)] if observations else examples()
    audit = []
    recorded = campaign(record, panels, audit=audit) if record else None
    if recorded:
        for row, tokens in zip(recorded, audit, strict=True):
            row["selections"] = tokens
    report = evaluate(panels, recorded, stress=not observations)
    directory(folder, verify)
    artifact(folder / "comparison.json", encode(report), verify)
    artifact(folder / "index.html", render(report), verify)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--observations", type=Path)
    parser.add_argument("--repository", type=Path)
    parser.add_argument("--record", type=Path, help="Local simulation-only model replay")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    try:
        result = compare(
            args.output,
            observations=args.observations,
            repository=args.repository,
            record=args.record,
            verify=args.verify,
        )
    except (OSError, InputError, ValueError, RecursionError) as exc:
        parser.error(str(exc))
    for name, policy in result["policies"].items():
        print(name, policy["summary"])
    if masks := result["masks"]:
        for key in ("greedy", "lookahead"):
            print(
                "masks",
                key,
                len(masks),
                sum(r[key]["unique"] for r in masks),
                sum(r[key]["inspections"] for r in masks),
            )


if __name__ == "__main__":
    main()

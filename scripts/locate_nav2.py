"""EA-018. Pin, inspect and score historical upstream localization independently."""

import argparse
from pathlib import Path

from evals.edge_clips import artifact
from evals.nav2_agent import campaign, disclosure, load
from evals.nav2_archive import fetch
from evals.nav2_review import evaluate
from scripts.compare_edge import directory, encode


def compare(cache, folder, record=None, *, verify=False):
    from evals.nav2_view import render

    turns = campaign(cache, record) if record else None
    report = evaluate(load(cache), turns)
    directory(folder, verify)
    artifact(folder / "review.json", encode(report), verify)
    artifact(folder / "index.html", render(report), verify)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--verify", action="store_true")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--fetch", action="store_true")
    modes.add_argument("--preview", action="store_true")
    modes.add_argument("--live", metavar="APPROVAL")
    modes.add_argument("--record", type=Path)
    args = parser.parse_args()
    if args.verify and (args.fetch or args.preview or args.live is not None):
        parser.error("Verify is offline and requires an existing review")
    if bool(args.output) == bool(args.fetch or args.preview):
        parser.error("Specify output only for live recording or review")
    try:
        if args.fetch:
            print("verified public blobs", fetch(args.cache))
        elif args.preview:
            items = load(args.cache)
            preview = disclosure(items)
            preview.pop("requests")
            print(
                encode(
                    dict(
                        **preview,
                        catalogs=[s.catalog for s in items],
                        symptoms=[s.symptom for s in items],
                    )
                ).decode()
            )
        elif args.live is not None:
            turns = campaign(args.cache, args.output, approval=args.live)
            print("turns", [(i + 1, t.status) for i, t in turns])
            return int(len(turns) != 6 or any(t.status != "ok" for _, t in turns))
        else:
            report = compare(args.cache, args.output, args.record, verify=args.verify)
            print(report["summary"], report["requests"], report["cost_microcny"])
    except (ValueError, OSError, RecursionError) as exc:
        parser.error("Live campaign failed" if args.live is not None else str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

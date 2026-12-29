"""P2-D. Review upstream tickets offline, with optional separately approved model runs."""

import argparse
from pathlib import Path

from evals import nav2_agent, smoother_archive, smoother_review
from evals.edge_clips import artifact
from scripts.compare_edge import directory, encode


def compare(cache, output, *, record=None, verify=False):
    from evals.smoother_view import render

    items, _ = smoother_archive.load(cache)
    raw = smoother_archive.attachment(cache)
    turns = nav2_agent.smoother_campaign(cache, record) if record is not None else None
    report = smoother_review.evaluate(items, raw, turns)
    data, page = encode(report), render(report)
    directory(output, verify)
    artifact(output / "tickets.json", data, verify)
    artifact(output / "index.html", page, verify)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--verify", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fetch", action="store_true")
    mode.add_argument("--preview", action="store_true")
    mode.add_argument("--live", metavar="APPROVAL")
    mode.add_argument("--record", type=Path)
    args = parser.parse_args()
    if args.verify and (args.fetch or args.preview or args.live is not None):
        parser.error("Verify requires offline scoring")
    if (args.preview or args.fetch) == (args.output is not None):
        parser.error("Specify --output only for scoring or a new model campaign")
    try:
        if args.fetch:
            smoother_archive.fetch(args.cache)
        elif args.preview:
            items, pins = smoother_archive.load(args.cache)
            preview = nav2_agent.disclosure(items, pins=pins)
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
            turns = nav2_agent.smoother_campaign(args.cache, args.output, approval=args.live)
            print("turns", [(i + 1, t.status) for i, t in turns])
            return int(
                len(turns) != 2 * len(smoother_archive.inventory())
                or any(t.status != "ok" for _, t in turns)
            )
        else:
            report = compare(args.cache, args.output, record=args.record, verify=args.verify)
            for method, row in report["source"]["summary"].items():
                print(
                    method,
                    "correct file",
                    row["correct_file"],
                    "nearby",
                    row["nearby"],
                    "exact",
                    row["exact"],
                    "tokens",
                    row["tokens"],
                )
            print("verified" if args.verify else "created", args.output / "index.html")
    except (ValueError, OSError, RecursionError) as exc:
        parser.error("Campaign failed" if args.live is not None else str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""EA-007: local review library, paired evaluation and offline promotion guard."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from edge.collector_guard import read
from evals.edge_clips import artifact
from evals.edge_dataset_view import render
from evals.edge_gate import evaluate
from evals.edge_label_view import sheet
from evals.edge_library import Review, add, append, fingerprint, snapshot
from evals.edge_sources import simulation, station
from scripts.compare_edge import directory, encode
from scripts.retain_edge import unpack_demo


def run(output, *, library=None, campaigns=(), demo=False, verify=False):
    pairs = list(snapshot(library)) if library else []
    if demo:
        with TemporaryDirectory() as path:
            unpack_demo(Path(path))
            pairs.extend(simulation(Path(path)))
    for folder in campaigns:
        pairs.extend(simulation(folder))
    report = evaluate(pairs)
    directory(output, verify)
    expected = {"evaluation.json", "index.html"}
    for sample, previous in pairs:
        if sample.origin != "simulation":
            name = f"review-{fingerprint(sample)}.html"
            expected.add(name)
            artifact(output / name, sheet(sample, previous).encode(), verify)
    artifact(output / "index.html", render(report).encode(), verify)
    artifact(output / "evaluation.json", encode(report), verify)
    if {p.name for p in output.iterdir()} != expected:
        raise ValueError("Unexpected evaluation artifacts")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    source = commands.add_parser("add", help="Import a verified station into a local library")
    source.add_argument("--library", type=Path, required=True)
    source.add_argument("--station", type=Path, required=True)
    source.add_argument("--edge-sha256", required=True)
    source.add_argument("--origin", choices=("lab", "field"), default="lab")
    review = commands.add_parser("review", help="Append a downloaded review")
    review.add_argument("--library", type=Path, required=True)
    review.add_argument("--file", type=Path, required=True)
    run_cmd = commands.add_parser("evaluate", help="Publish or verify a review snapshot")
    run_cmd.add_argument("--library", type=Path)
    run_cmd.add_argument("--demo", action="store_true")
    run_cmd.add_argument("--campaign", action="append", default=[], type=Path)
    run_cmd.add_argument("--output", type=Path, required=True)
    run_cmd.add_argument("--verify", action="store_true")
    run_cmd.add_argument(
        "--require-reviewable",
        action="store_true",
        help="Exit 2 if the offline gate blocks promotion",
    )
    a = parser.parse_args()
    if a.command == "add":
        print(add(a.library, station(a.station, a.edge_sha256, a.origin)))
    elif a.command == "review":
        print(append(a.library, Review.model_validate_json(json.dumps(read(a.file)))))
    else:
        if not (a.library or a.demo or a.campaign):
            parser.error("Supply --library, --demo or --campaign")
        report = run(
            a.output, library=a.library, campaigns=a.campaign, demo=a.demo, verify=a.verify
        )
        print(
            json.dumps(
                {"dataset_sha256": report["dataset_sha256"], "gate": report["gate"]}, indent=2
            )
        )
        if a.require_reviewable and report["gate"]["status"] == "blocked":
            raise SystemExit(2)


if __name__ == "__main__":
    main()

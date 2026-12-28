"""EA-013: find a counterexample to a publisher fix using verified archives and numeric replay."""

import argparse
from pathlib import Path

from evals.edge_clips import artifact
from evals.patch_inquiry import evaluate
from evals.patch_inquiry_view import render
from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError
from scripts.compare_edge import directory, encode
from scripts.engineering_catalog import ROOT, collect, demo_catalog
from scripts.jazzy_bench.bridge_versions import VERSIONS


def run(output, *, recordings=(), git=(), verify=False):
    if recordings:
        names = {name for name, _ in recordings}
        sources = {name: (repo, commit, path) for name, repo, commit, path in git}
        if (
            len(names) != len(recordings)
            or not names <= VERSIONS.keys()
            or len(sources) != len(git)
            or not sources.keys() <= names
        ):
            raise ValueError("Select distinct registered recordings and matching Git sources")
        catalog = collect(
            ROOT / "examples/regression/bridge",
            [(n, Path(p)) for n, p in recordings],
            ["--demo"],
            sources,
        )
    elif git:
        raise ValueError("Git binding requires --recorded")
    else:
        catalog = demo_catalog()
    report = evaluate(catalog)
    page = render(report).encode()
    directory(output, verify)
    artifact(output / "inquiry.json", encode(report), verify)
    artifact(output / "index.html", page, verify)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument(
        "--recorded", action="append", nargs=2, metavar=("VERSION", "GATE_DIRECTORY"), default=[]
    )
    parser.add_argument(
        "--git-source",
        action="append",
        nargs=4,
        metavar=("VERSION", "REPO", "REVISION", "PATH"),
        default=[],
    )
    args = parser.parse_args()
    try:
        result = run(args.output, recordings=args.recorded, git=args.git_source, verify=args.verify)
    except (ValueError, InputError, StoreError, OSError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    for row in result["versions"]:
        print(row["candidate"]["name"], row["order"], row["decision"], row["gate"])
    print(result["first_counterexample"])
    # A review can reproduce a real failing gate. Never turn that into a green CI status.
    if any(
        row["gate"] != "passed" or row["decision"] != "no_regression_observed"
        for row in result["versions"]
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

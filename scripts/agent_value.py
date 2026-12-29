"""P2-C. Offline, paired evidence review. No live provider or external checkout."""

import argparse
import json
from pathlib import Path

from evals import location_value, probe_value
from evals.edge_clips import artifact
from evals.stamp_cases import examples
from evals.value_view import render
from nav2_triage.application.ports import InputError
from scripts.compare_edge import directory, encode
from scripts.verify_motion import REFERENCE, observed, replay


def field_review(root):
    reference = json.loads(REFERENCE.read_bytes())
    rows = []
    for entry in reference["recordings"]:
        report = replay(root, entry)
        rows.append(
            dict(source=entry["source"], limitations=report.limitations, **observed(report))
        )
    return dict(
        recordings=rows,
        events=sum(sum(row["outcomes"].values()) for row in rows),
        eligible=0,
        root_cause_accuracy=None,
        reason="no_independent_labels_or_control_chain",
    )


def compare(output, *, cache=None, record=None, bags=None, verify=False):
    if record is not None and cache is None:
        raise ValueError("Historical model replay requires --cache")
    result = dict(
        schema_version="agent-value/v1",
        new_requests=0,
        source=location_value.evaluate(cache, record) if cache is not None else None,
        probes=probe_value.evaluate(examples()),
        field=field_review(bags) if bags is not None else None,
    )
    data, page = encode(result), render(result)
    directory(output, verify)
    artifact(output / "value.json", data, verify)
    artifact(output / "index.html", page, verify)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", type=Path, help="Pinned EA-018 source cache")
    parser.add_argument(
        "--record", type=Path, help="Existing EA-018 provider receipts, replay only"
    )
    parser.add_argument("--bags", type=Path, help="P2-B DB3 folder, excluded from accuracy metrics")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    try:
        result = compare(**vars(args))
    except (InputError, OSError, ValueError, RecursionError) as exc:
        parser.error(str(exc))
    if source := result["source"]:
        for name, row in source["summary"].items():
            print(name, "nearby", row["nearby"], "exact", row["exact"], "cited", row["cited"])
    for name, row in result["probes"]["mask_summary"].items():
        print(name, "verified", row["verified"], "/", row["cases"], "inspections", row["probes"])
    if result["field"]:
        print("field events excluded", result["field"]["events"])
    print("verified" if args.verify else "created", args.output / "index.html")


if __name__ == "__main__":
    main()

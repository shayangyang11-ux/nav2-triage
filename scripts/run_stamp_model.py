"""Explicitly authorized single pass. Only pinned demo panels, never operator observations."""

import argparse
import json
from pathlib import Path

from evals.edge_clips import artifact
from evals.stamp_cases import examples
from evals.stamp_inquiry import run
from evals.stamp_model import TrialModel, Turn, disclosure
from nav2_triage.application.ports import InputError
from scripts.compare_edge import directory, encode


def stop(row):
    return not row["usage_known"] or row["reason"] in (
        "reservation_exceeded",
        "model_refusal",
        "cancelled",
    )


def campaign(folder, panels, *, approval=None, audit=None):
    preview = disclosure(panels)
    replay = approval is None
    clients = None if replay else TrialModel.campaign(panels, approval)
    directory(folder, replay)
    artifact(folder / "approval.json", encode(preview), replay)
    rows = []
    for i, panel in enumerate(panels):
        path = folder / f"turns-{i}.json"
        if replay:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 8192:
                raise ValueError("Invalid response record")
            data = json.loads(path.read_bytes())
            if not isinstance(data, list) or not 1 <= len(data) <= 3:
                raise ValueError("Expected one to three responses")
            model = TrialModel(panel.table, [Turn.model_validate(t) for t in data])
        else:
            model = clients[i]
        row = run(panel, model)
        if audit is not None:
            audit.append([turn.selection for turn in model.turns])
        artifact(path, encode([t.model_dump(mode="json") for t in model.turns]), replay)
        if replay and (row["requests"] != len(model.turns) or row["reason"] == "model_error"):
            raise ValueError("Incomplete model trace")
        rows.append(row)
        artifact(folder / f"outcome-{i}.json", encode(row), replay)
        if stop(row):
            break
    artifact(folder / "results.json", encode(rows), replay)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preview", action="store_true")
    mode.add_argument("--live", metavar="APPROVAL")
    mode.add_argument("--verify", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        panels = examples()
        if args.preview:
            print(encode(disclosure(panels)).decode())
            return 0
        if not args.output:
            parser.error("Select an output folder")
        rows = campaign(args.output, panels, approval=args.live)
    except (OSError, InputError, ValueError, RecursionError):
        parser.error("Check the demo, approval, key, response record and output directory")
    for r in rows:
        print(
            r["reason"],
            r["claim"],
            [h["probe"] for h in r["history"]],
            r["requests"],
            r["usage"],
            r["usage_known"],
        )
    # A faithful offline replay of a rejected answer is still a successful verification.
    return int(
        not args.verify
        and (len(rows) != len(panels) or any(r["status"] != "completed" for r in rows))
    )


if __name__ == "__main__":
    raise SystemExit(main())

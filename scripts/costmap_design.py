"""Freeze K7 regression tests in a new folder. No scoring inputs here."""

import argparse
import json
from pathlib import Path

from evals.edge_clips import artifact
from evals.p3.design import baselines
from evals.p3.flash import ROLES, campaign, disclosure, payload
from evals.p3.program import READS
from scripts.compare_edge import directory, encode


def freeze(folder, *, approval=None, replay=False, verify=False):
    if approval is not None and (replay or verify):
        raise ValueError("Replay cannot dispatch")
    directory(folder, verify)
    rows = baselines()
    if replay or approval is not None:
        rows.update(campaign(folder / "turns", approval))
    artifact(folder / "plans.json", encode(rows), verify)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--preview", action="store_true")
    modes.add_argument("--verify", action="store_true")
    modes.add_argument("--live", metavar="APPROVAL")
    args = parser.parse_args()
    if args.preview:
        manifest = disclosure()
        manifest.pop("requests")
        print(
            encode(
                dict(
                    **manifest,
                    sections=READS,
                    templates={role: json.loads(payload(role, {})) for role in ROLES},
                )
            ).decode()
        )
        return 0
    if args.output is None:
        parser.error("--output is required")
    rows = freeze(
        args.output,
        approval=args.live,
        verify=args.verify,
        replay=args.verify and (args.output / "turns").is_dir(),
    )
    for name, row in rows.items():
        print(name, row["status"], row["reads"], row["calls"], row.get("usage"))
    return int(any(not r["runs"] for r in rows.values()))


if __name__ == "__main__":
    raise SystemExit(main())

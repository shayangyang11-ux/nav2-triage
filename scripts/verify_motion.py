"""Recheck five pinned public recordings locally. No downloads or upstream code."""

import argparse
import json
from collections import Counter
from pathlib import Path

from nav2_triage.adapters.recording.db3 import read_db3
from nav2_triage.application.motion_review import review_motion
from nav2_triage.application.ports import InputError

REFERENCE = Path(__file__).resolve().parents[1] / "examples/field/turtlebot3-motion.json"


def observed(report):
    return {
        "sha256": report.recording_sha256,
        "messages": sum(t.count for t in report.tracks),
        "status": report.status,
        "outcomes": dict(Counter(e.outcome for e in report.events)),
        "brackets": [
            [e.command_rows[1], left.row, right.row, left.delta_ns, right.delta_ns]
            for e in report.events
            if e.feedback_bracket
            for left, right in [e.feedback_bracket]
        ],
    }


def replay(root, row):
    source = Path(row["source"])
    options = (root / source, root / source.name, root / (source.parent.name + ".db3"))
    path = next((p for p in options if p.is_file()), options[0])
    report = review_motion(path, read_db3, row["command_topic"], row["odom_topic"])
    actual = observed(report)
    changed = [k for k, value in actual.items() if row[k] != value]
    if changed:
        raise ValueError("mismatch " + ", ".join(changed))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directory", type=Path, help="Repository root or flat directory of DB3 files"
    )
    root = parser.parse_args().directory
    failures = 0
    for row in json.loads(REFERENCE.read_bytes())["recordings"]:
        source = Path(row["source"])
        try:
            report = replay(root, row)
        except ValueError as exc:
            failures += 1
            print(source.name, exc)
            continue
        except (OSError, InputError) as exc:
            failures += 1
            print(source.name, exc.code if isinstance(exc, InputError) else "io_error")
            continue
        print(source.name, report.status, len(report.events), "events matched")
    return int(failures > 0)


if __name__ == "__main__":
    raise SystemExit(main())

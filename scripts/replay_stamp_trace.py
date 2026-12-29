"""Dev-only MCAP replay of the pinned public #5857 simulation trace.

The source has only header stamps. Synthetic ticks encode document order and
must never be interpreted as arrival delays, publish cadence or robot motion.
"""

import argparse
import json
from pathlib import Path

import yaml
from mcap_ros2.writer import Writer

from evals.smoother_archive import attachment
from evals.smoother_review import trace_review
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.preflight import preflight
from scripts.make_incidents import HEADER, TWIST, VECTOR, nested

SCHEMA = (
    "std_msgs/Header header\ngeometry_msgs/Twist twist\n"
    + HEADER
    + nested("geometry_msgs/Twist", TWIST)
    + VECTOR
)


def replay(cache: Path, folder: Path) -> None:
    raw = attachment(cache)
    expected = trace_review(raw)
    folder.mkdir(parents=True, exist_ok=False)
    recording = folder / "synthetic-order.mcap"
    topic = "/replay/synthetic_order/cmd_vel"
    with recording.open("xb") as stream:
        writer = Writer(stream)
        schema = writer.register_msgdef("geometry_msgs/msg/TwistStamped", SCHEMA)
        for i, message in enumerate(yaml.safe_load_all(raw), 1):
            if message is not None:
                tick = i * 1_000_000
                writer.write_message(topic, schema, message, log_time=tick, publish_time=tick)
        writer.finish()
    manifest = folder / "manifest.json"
    data = dict(
        schema_version="1",
        incident_id="SIM-5857-SYNTHETIC-ORDER",
        recording=recording.name,
        clock_domain="unknown",
        topics={"output": topic},
        window=dict(start_ns="0", end_ns=str((expected["frames"] + 1) * 1_000_000)),
    )
    manifest.write_text(json.dumps(data, indent=2), encoding="utf8")
    report = preflight(manifest, McapReader())
    findings = {f.kind: f for f in report.clock.stamp_findings if f.axis == "header"}
    changed = findings["changed"]
    if (
        report.clock.comparable
        or len(report.evidence) != expected["frames"]
        or changed.count != expected["changed_velocity_pairs"]
        or findings["repeated"].count + changed.count != expected["equal_pairs"]
        or set(findings) != {"repeated", "changed"}
        or not changed.before
    ):
        raise ValueError("Replay differs from pinned document-order counts")
    n = expected["example"]["second"]
    for witness, e, key in zip(
        (changed.before, changed.after),
        report.evidence[n - 2 : n],
        ("before", "after"),
        strict=True,
    ):
        values = expected["example"][key]
        if (
            witness.index != str(e.sample.ordinal)
            or witness.ns != str(expected["example"]["stamp_ns"])
            or witness.values != (values[0], values[1], values[5])
        ):
            raise ValueError("Wrong repeated-stamp witness")
    print(f"{len(report.evidence)} frames, {changed.count} changed pair, documents {n - 1}/{n}")
    print("Synthetic log/publish ticks, attribution blocked.", manifest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    replay(args.cache, args.output)

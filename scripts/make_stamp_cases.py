"""Synthetic paired MCAPs. Identical final commands, different evidence one hop earlier."""

import argparse
import json
from pathlib import Path

from mcap_ros2.writer import Writer

from scripts.make_incidents import MS, STAMPED_TWIST, TOPICS

CHAIN = ("upstream", "smoothed", "output")
Row = tuple[int, str, int, float]


def write_case(folder: Path, rows: list[Row], roles: tuple[str, ...] = CHAIN) -> Path:
    folder.mkdir(parents=True, exist_ok=False)
    recording = folder / "motion.mcap"
    with recording.open("xb") as stream:
        writer = Writer(stream)
        schema = writer.register_msgdef("geometry_msgs/msg/TwistStamped", STAMPED_TWIST)
        for log, role, stamp, x in sorted(rows, key=lambda row: row[0]):
            sec, ms = divmod(stamp, 1000)
            message = {
                "header": {"stamp": {"sec": sec, "nanosec": ms * MS}, "frame_id": "base_link"},
                "twist": {
                    "linear": {"x": x, "y": 0.0, "z": 0.0},
                    "angular": {"x": 0.0, "y": 0.0, "z": 0.0},
                },
            }
            writer.write_message(
                TOPICS.get(role, "/demo/" + role),
                schema,
                message,
                log_time=log * MS,
                publish_time=log * MS,
            )
        writer.finish()
    manifest = folder / "manifest.json"
    data = dict(
        schema_version="1",
        incident_id="SYNTHETIC-STAMPS-" + folder.name,
        recording=recording.name,
        window=dict(start_ns=str(1000 * MS), end_ns=str(2000 * MS)),
        clock_domain="simulation",
        deployment=dict(config_id="stamp-demo", control_chain=[*roles, "odometry"]),
        topics={r: TOPICS.get(r, "/demo/" + r) for r in roles},
        role_clocks={
            r: dict(domain="simulation", source="test", header_on_log_clock=True) for r in roles
        },
    )
    manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf8")
    return manifest


def scenario(name: str) -> list[Row]:
    rows: list[Row] = []
    for t in range(1050, 1901, 50):
        speed = round(0.45 - (t - 1050) / 4000, 5)
        for i, role in enumerate(CHAIN):
            if t == 1450 and role == "upstream" and name == "one-input":
                continue
            stamp = t - 5
            if t == 1450 and (role != "upstream" or name == "at-input"):
                stamp -= 50
            rows.append((t + i * 10, role, stamp, speed))
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    root = parser.parse_args().output
    for name in ("at-input", "at-smoother", "one-input"):
        print(write_case(root / name, scenario(name)))

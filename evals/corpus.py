"""Synthetic CDR inputs only. No verdicts or expected results are written to manifests."""

import json
import shutil
from dataclasses import dataclass
from pathlib import Path

from mcap.writer import CompressionType
from mcap_ros2.writer import Writer

from scripts.make_incidents import (
    GOALS,
    MS,
    ODOM,
    SCAN,
    TOPICS,
    TWIST,
    VECTOR,
    header,
    nested,
    twist,
)

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "incidents"
LOG = (
    "builtin_interfaces/Time stamp\nuint8 level\nstring name\nstring msg\n"
    "string file\nstring function\nuint32 line\n"
    + nested("builtin_interfaces/Time", "int32 sec\nuint32 nanosec")
)


@dataclass(frozen=True)
class Scenario:
    silence: str = ""
    omit: str = ""
    terminal: int = 0
    monitor: str = ""
    delayed_scan: bool = False
    stale: bool = False
    tf_error: bool = False
    feedback_only: bool = False
    reset: bool = False


CASES = {
    "A01": Scenario(silence="upstream"),
    "A02": Scenario(silence="smoothed"),
    "A03": "stale",
    "A04": Scenario(monitor="invalid source", delayed_scan=True),
    "A05": Scenario(monitor="invalid source", tf_error=True),
    "A06": Scenario(feedback_only=True),
    "N01": Scenario(terminal=4),
    "N02": Scenario(terminal=5),
    "N03": "protection",
    "U01": Scenario(omit="smoothed"),
    "U02": Scenario(reset=True),
    "U03": Scenario(terminal=5, monitor="FrontStop"),
}


def _record(path: Path, case: Scenario, topics: dict[str, str], shift: int) -> None:
    with path.open("wb") as stream:
        writer = Writer(stream, compression=CompressionType.NONE)
        velocity = writer.register_msgdef("geometry_msgs/msg/Twist", TWIST + VECTOR)
        odom = writer.register_msgdef("nav_msgs/msg/Odometry", ODOM)
        scan = writer.register_msgdef("sensor_msgs/msg/LaserScan", SCAN)
        goals = writer.register_msgdef("action_msgs/msg/GoalStatusArray", GOALS)
        monitor = writer.register_msgdef(
            "nav2_msgs/msg/CollisionMonitorState", "uint8 action_type\nstring polygon_name\n"
        )
        log = writer.register_msgdef("rcl_interfaces/msg/Log", LOG)

        def send(role, schema, data, when):
            writer.write_message(topics[role], schema, data, log_time=when, publish_time=when)

        for i in range(10, 25):
            t = shift + (i - 3 if case.reset and i == 22 else i) * 100 * MS
            if not case.delayed_scan or i >= 21:
                send(
                    "observation",
                    scan,
                    {
                        "header": header(
                            min(t - 40 * MS, shift + 1410 * MS) if case.stale else t - 40 * MS,
                            "laser",
                        ),
                        "angle_min": -0.1,
                        "angle_max": 0.1,
                        "angle_increment": 0.1,
                        "range_min": 0.05,
                        "range_max": 10.0,
                        "ranges": [1.2, 0.18 if case.monitor == "FrontStop" else 1.1, 1.2],
                        "intensities": [],
                    },
                    t - 20 * MS,
                )
            if i == 19 or (i == 20 and case.terminal):
                send(
                    "navigation",
                    goals,
                    {
                        "status_list": [
                            {
                                "goal_info": {
                                    "goal_id": {"uuid": [17] * 16},
                                    "stamp": {"sec": 0, "nanosec": 1},
                                },
                                "status": 2 if i == 19 else case.terminal,
                            }
                        ]
                    },
                    t - 10 * MS,
                )
            if i == 20 and case.tf_error:
                stamp = t - 8 * MS
                send(
                    "log",
                    log,
                    {
                        "stamp": header(stamp, "")["stamp"],
                        "level": 40,
                        "name": "collision_monitor",
                        "msg": "Transform lookup failed from laser to base_link",
                        "file": "",
                        "function": "",
                        "line": 0,
                    },
                    stamp,
                )
            if i == 20 and case.monitor:
                send(
                    "monitor", monitor, {"action_type": 1, "polygon_name": case.monitor}, t - 5 * MS
                )
            for role in ("upstream", "smoothed", "output"):
                if role == case.omit or (role == case.silence and i >= 19):
                    continue
                zero = i >= 20 and (
                    case.terminal
                    or (role == "smoothed" and case.silence == "upstream")
                    or (role == "output" and not case.feedback_only)
                )
                send(role, velocity, twist(0.0 if zero else 0.4), t)
            send(
                "odometry",
                odom,
                {
                    "header": header(t, "odom"),
                    "child_frame_id": "base_link",
                    "pose": {"pose": {"orientation": {"w": 1}}, "covariance": [0.0] * 36},
                    "twist": {"twist": twist(0.4 if i < 21 else 0.0), "covariance": [0.0] * 36},
                },
                t,
            )
        writer.finish()


def generate(root: Path, *, shifted: bool = False) -> dict[str, Path]:
    """Shift the full clock and remap topics for a metamorphic repeat, not a blind test."""
    root.mkdir(parents=True, exist_ok=False)
    result = {}
    shift = 1_700_000_000_000_000_000 if shifted else 0
    for key, case in CASES.items():
        folder = root / key
        folder.mkdir()
        manifest = folder / "manifest.json"
        result[key] = manifest
        if isinstance(case, str) and not shifted:
            shutil.copyfile(EXAMPLES / f"{case}.json", manifest)
            shutil.copyfile(EXAMPLES / f"{case}.mcap", folder / f"{case}.mcap")
            continue
        if isinstance(case, str):
            # Rewrite all clock fields including embedded headers in the variant.
            case = Scenario(
                monitor="FrontStop" if case == "protection" else "invalid source",
                stale=case == "stale",
            )
        data = json.loads((EXAMPLES / "stale.json").read_bytes())
        topics = {
            role: topic.replace("/demo/", "/cell_04/robot_7/" if shifted else "/demo/")
            for role, topic in TOPICS.items()
        }
        data.update(incident_id=key, recording="data.mcap", topics=topics)
        data["window"] = {k: str(int(v) + shift) for k, v in data["window"].items()}
        _record(folder / "data.mcap", case, {**topics, "log": "/rosout"}, shift)
        manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return result

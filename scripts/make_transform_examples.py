"""Extend the public A05 recording with synthetic ROS 2 TFMessage channels."""

import json
import math
from pathlib import Path

from mcap.reader import make_reader
from mcap.writer import CompressionType, Writer
from mcap_ros2._dynamic import serialize_dynamic

from scripts.make_incidents import HEADER, MS, VECTOR, header, nested

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
TYPE = "tf2_msgs/msg/TFMessage"
SCHEMA = (
    "geometry_msgs/TransformStamped[] transforms\n"
    + nested(
        "geometry_msgs/TransformStamped",
        "std_msgs/Header header\nstring child_frame_id\ngeometry_msgs/Transform transform",
    )
    + HEADER
    + nested(
        "geometry_msgs/Transform",
        "geometry_msgs/Vector3 translation\ngeometry_msgs/Quaternion rotation",
    )
    + VECTOR
    + nested("geometry_msgs/Quaternion", "float64 x\nfloat64 y\nfloat64 z\nfloat64 w")
)


def transform(parent, child, stamp, x, yaw=0.0):
    return {
        "header": header(stamp * MS, parent),
        "child_frame_id": child,
        "transform": {
            "translation": {"x": x, "y": 0.0, "z": 0.0},
            "rotation": {"x": 0.0, "y": 0.0, "z": math.sin(yaw / 2), "w": math.cos(yaw / 2)},
        },
    }


def write_recording(path, kind):
    with (EXAMPLES / "investigation/tf.mcap").open("rb") as stream:
        records = list(make_reader(stream).iter_messages())
    with path.open("wb") as output:
        writer = Writer(output, compression=CompressionType.NONE)
        writer.start(profile="ros2")
        channels = {}
        rows = []
        for schema, channel, msg in records:
            if channel.topic not in channels:
                sid = writer.register_schema(schema.name, schema.encoding, schema.data)
                channels[channel.topic] = writer.register_channel(
                    channel.topic, channel.message_encoding, sid
                )
            rows.append((msg.log_time, channels[channel.topic], msg.data, msg.publish_time))
        sid = writer.register_schema(TYPE, "ros2msg", SCHEMA.encode())
        encode = serialize_dynamic(TYPE, SCHEMA)[TYPE]
        dynamic = writer.register_channel("/tf", "cdr", sid)
        static = writer.register_channel("/tf_static", "cdr", sid)

        def send(t, ch, *values):
            rows.append((t * MS, ch, encode({"transforms": list(values)}), t * MS))

        if kind == "latest":
            send(850, static, transform("mount", "laser", 0, 0.2))
            send(1931, dynamic, transform("gimbal", "mount", 1930, 0.0))
            send(1942, dynamic, transform("base_link", "gimbal", 1940, 0.0))
            send(1971, dynamic, transform("gimbal", "mount", 1970, 0.04))
            send(1992, dynamic, transform("base_link", "gimbal", 1990, 0.1))
        else:
            send(
                850,
                static,
                transform("mount", "laser", 0, 0.2),
                transform("unlinked" if kind == "broken" else "base_link", "mount", 0, 0.1),
            )
        start = 1970 if kind == "past" else 1940
        send(start + 1, dynamic, transform("odom", "base_link", start, 0.0))
        send(1991, dynamic, transform("odom", "base_link", 1990, 0.05, 0.1))
        # An event at or after the monitor request must not rescue a future lookup.
        send(2005, dynamic, transform("odom", "base_link", 2004, 0.064, 0.12))
        for log, ch, data, publish in sorted(rows, key=lambda r: r[0]):
            writer.add_message(ch, log, data, publish)
        writer.finish()


def build(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    original = (EXAMPLES / "configuration/monitor.yaml").read_text("utf-8")
    for kind in ("motion", "broken", "past", "latest"):
        write_recording(folder / f"{kind}.mcap", kind)
    for mode in ("shift", "latest"):
        config = (
            original
            + f"\n    base_shift_correction: {'true' if mode == 'shift' else 'false'}\n    odom_frame_id: odom\n"
        )
        (folder / f"{mode}.yaml").write_text(config, encoding="utf-8", newline="\n")
    for case in ("covered", "future", "past", "broken", "gap", "latest", "unknown"):
        data = json.loads((EXAMPLES / "investigation/tf.json").read_bytes())
        recording = case if case in ("past", "broken", "latest") else "motion"
        data.update(
            incident_id="TF-" + case,
            recording=f"{recording}.mcap",
            parameters="latest.yaml" if case == "latest" else "shift.yaml",
        )
        data["topics"].update(tf="/tf", tf_static="/tf_static")
        data["role_clocks"]["tf"] = data["role_clocks"]["observation"]
        query = {
            "schema_version": "nav2-tf/v1",
            "include_static_history": True,
            "max_interpolation_gap_ns": str((25 if case == "gap" else 80) * MS),
        }
        if case not in ("latest", "unknown"):
            query["target_time_ns"] = str((1994 if case == "future" else 1985) * MS)
        data["deployment"].update(
            parameter_binding={
                "schema_version": "nav2-jazzy/v1",
                "node": "/demo/collision_monitor",
            },
            transform_query=query,
        )
        (folder / f"{case}.json").write_text(
            json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n"
        )


if __name__ == "__main__":
    build(EXAMPLES / "transforms")

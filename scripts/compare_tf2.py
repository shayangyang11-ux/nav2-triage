"""Compare synthetic report JSON with ROS 2 Jazzy tf2_py.BufferCore in a ROS environment."""

import json
import math
import sys
from pathlib import Path

import tf2_py
from builtin_interfaces.msg import Time
from geometry_msgs.msg import TransformStamped


def stamp(ns):
    sec, nanosec = divmod(int(ns), 1_000_000_000)
    return Time(sec=sec, nanosec=nanosec)


def load_buffer(snapshot):
    buffer = tf2_py.BufferCore()
    for row in snapshot["evidence"]:
        sample = row["sample"]
        # Fixed independently by the public test vector, not the computed report cutoff.
        if int(sample["log_ns"]) >= 1_995_000_000:
            continue
        for item in sample.get("transforms", ()):
            t = TransformStamped()
            t.header.stamp = stamp(item["stamp_ns"])
            t.header.frame_id = item["parent"]
            t.child_frame_id = item["child"]
            v, q = t.transform.translation, t.transform.rotation
            v.x, v.y, v.z = item["pose"]["translation"]
            q.x, q.y, q.z, q.w = item["pose"]["rotation_xyzw"]
            insert = (
                buffer.set_transform_static if row["role"] == "tf_static" else buffer.set_transform
            )
            insert(t, "fixture")
    return buffer


def compare(name, doc):
    review = doc["transform_review"]
    buffer = load_buffer(doc["snapshot"])
    try:
        if name == "latest":
            ref = buffer.lookup_transform_core("base_link", "laser", stamp(0))
        else:
            target = 1_994_000_000 if name == "future" else 1_985_000_000
            ref = buffer.lookup_transform_full_core(
                "base_link", stamp(target), "laser", stamp(1_960_000_000), "odom"
            )
    except tf2_py.ExtrapolationException as exc:
        if (
            name not in ("future", "past")
            or name not in str(exc).lower()
            or review["status"] != name + "_extrapolation"
        ):
            raise
        return review["status"]
    except (tf2_py.ConnectivityException, tf2_py.LookupException):
        if name != "broken" or review["status"] != "disconnected":
            raise
        return "disconnected"
    if name == "gap" and review["status"] == "sampling_gap" and review["pose"] is None:
        return "policy difference: tf2 interpolates, configured gap limit blocks publication"
    if review["status"] != "available":
        raise ValueError("Unexpected missing transform")
    if name == "latest":
        actual = ref.header.stamp.sec * 1_000_000_000 + ref.header.stamp.nanosec
        if actual != 1_970_000_000 or int(review["legs"][0]["time_ns"]) != actual:
            raise ValueError("Latest common timestamp mismatch")
    v, q = ref.transform.translation, ref.transform.rotation
    position = math.dist((v.x, v.y, v.z), review["pose"]["translation"])
    rotation = min(
        math.dist([s * a for a in (q.x, q.y, q.z, q.w)], review["pose"]["rotation_xyzw"])
        for s in (-1, 1)
    )
    if max(position, rotation) > 1e-9:
        raise ValueError("Pose mismatch")
    return f"translation error {position:.3g} m, quaternion distance {rotation:.3g}"


def main(folder: Path) -> None:
    for name in ("covered", "latest", "past", "future", "broken", "gap"):
        print(name, compare(name, json.loads((folder / f"{name}.json").read_bytes())))


if __name__ == "__main__":
    main(Path(sys.argv[1]))

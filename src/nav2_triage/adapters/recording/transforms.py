"""Convert one ROS TFMessage atomically, preserving the transform array index."""

from typing import Any

from nav2_triage.domain.transforms import Pose, StampedPose


def decode_transforms(message: Any) -> tuple[StampedPose, ...]:
    if len(message.transforms) > 128:
        raise ValueError("Transform array limit")
    rows: list[StampedPose] = []
    for item in message.transforms:
        stamp = item.header.stamp
        if not (
            type(stamp.sec) is int
            and type(stamp.nanosec) is int
            and 0 <= stamp.nanosec < 1_000_000_000
        ):
            raise ValueError("Invalid transform time")
        t, q = item.transform.translation, item.transform.rotation
        rows.append(
            StampedPose(
                parent=item.header.frame_id,
                child=item.child_frame_id,
                stamp_ns=str(stamp.sec * 1_000_000_000 + stamp.nanosec),
                pose=Pose(translation=(t.x, t.y, t.z), rotation_xyzw=(q.x, q.y, q.z, q.w)),
            )
        )
    return tuple(rows)

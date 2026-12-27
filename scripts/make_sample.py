"""Generate the synthetic, distributable two-channel fixture with no ROS installation."""

import struct
from pathlib import Path

from mcap.writer import CompressionType, Writer

ROOT = Path(__file__).resolve().parents[1]
TWIST = b"""geometry_msgs/Vector3 linear
geometry_msgs/Vector3 angular
================================================================================
MSG: geometry_msgs/Vector3
float64 x
float64 y
float64 z
"""


def build(target: Path) -> None:
    with target.open("wb") as stream:
        writer = Writer(stream, compression=CompressionType.NONE, enable_data_crcs=True)
        writer.start(profile="ros2", library="nav2-triage-demo-v1")
        schema = writer.register_schema("geometry_msgs/msg/Twist", "ros2msg", TWIST)
        upstream = writer.register_channel("/demo/cmd_vel_nav", "cdr", schema)
        output = writer.register_channel("/demo/cmd_vel", "cdr", schema)
        for tick in range(7):
            t = 1_000_000_000 + tick * 100_000_000
            for channel in (upstream, output):
                if channel == upstream and tick in {3, 4}:
                    continue
                speed = 0.0 if channel == output and tick in {3, 4} else 0.4
                # Little-endian CDR encapsulation followed by two Vector3 values.
                payload = b"\x00\x01\x00\x00" + struct.pack("<6d", speed, 0, 0, 0, 0, 0)
                writer.add_message(channel, t, payload, t, sequence=tick)
        writer.finish()


if __name__ == "__main__":
    build(ROOT / "examples" / "stop" / "stop.mcap")

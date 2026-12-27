"""Exercise the field probe against isolated, synthetic ROS 2 graph endpoints."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def run():
    if os.environ.get("ROS_LOCALHOST_ONLY") != "1" or os.environ.get("ROS_DOMAIN_ID") != "25":
        raise SystemExit("Use the isolated compose.ros.yaml services")
    import rclpy
    from std_msgs.msg import String

    topic = "/triage_demo/metadata"
    profile = {
        "schema_version": "driver-profile/v1",
        "device_id": "graph-smoke",
        "domain_id": 25,
        "require_mcap": False,
        "components": {
            "demo": {
                "required": True,
                "packages": ["std_msgs"],
                "interfaces": [
                    {"topic": topic, "direction": direction, "types": ["std_msgs/msg/String"]}
                    for direction in ("subscriber", "publisher")
                ],
            }
        },
    }
    rclpy.init(args=[])
    node = rclpy.create_node("fixture", namespace="/triage_demo")
    try:
        node.create_publisher(String, topic, 1)
        node.create_subscription(String, topic, lambda _: None, 1)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "profile.json"
            path.write_text(json.dumps(profile), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(Path(__file__).with_name("ros2_probe.py")), str(path)],
                stdout=subprocess.PIPE,
                timeout=20,
                check=False,
            )
            snapshot = json.loads(result.stdout)
            print(json.dumps(snapshot, indent=2))
            if (
                result.returncode
                or snapshot["domain_id"] != 25
                or not snapshot["packages"]["std_msgs"]
            ):
                raise SystemExit("ROS discovery or package lookup failed")
            observed = snapshot["topics"]
            expected = {
                ("publisher", "/triage_demo/fixture"),
                ("subscriber", "/triage_demo/fixture"),
            }
            if (
                set(observed) != {topic}
                or {
                    (item["direction"], item["node"])
                    for item in observed[topic]
                    if item["message_type"] == "std_msgs/msg/String"
                }
                != expected
            ):
                raise SystemExit("Unexpected ROS graph")
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    run()

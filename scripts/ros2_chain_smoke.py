"""Isolated ROS fixture. The endpoints exist for discovery only, no messages are sent."""

import os
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path


def run(mode):
    if os.environ.get("ROS_LOCALHOST_ONLY") != "1" or os.environ.get("ROS_DOMAIN_ID") != "25":
        raise SystemExit("Use compose.ros.yaml")
    if mode not in ("connected", "interrupted"):
        raise SystemExit("Unknown test case")
    import rclpy
    from action_msgs.msg import GoalStatusArray
    from geometry_msgs.msg import Twist
    from nav_msgs.msg import Odometry
    from rclpy.qos import QoSProfile, ReliabilityPolicy

    fault = mode == "interrupted"
    with ExitStack() as stack:
        rclpy.init(args=[])
        stack.callback(rclpy.shutdown)

        def fixture(name):
            node = rclpy.create_node(name, namespace="/lab")
            stack.callback(node.destroy_node)
            return node

        # Keep the fixture independent of the target to catch a wrong path or remapping.
        nodes = [fixture(name) for name in ("controller", "smoother", "mux", "monitor")]
        nodes.append(fixture("recorder" if fault else "base"))
        for index, topic in enumerate(("/lab/nav", "/lab/smooth", "/lab/selected", "/lab/drive")):
            qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE)
            if fault and topic == "/lab/smooth":
                qos.reliability = ReliabilityPolicy.BEST_EFFORT
            nodes[index].create_publisher(Twist, topic, qos)
            nodes[index + 1].create_subscription(
                Twist,
                topic,
                lambda _: None,
                QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE),
            )
        fixture("estimator").create_publisher(Odometry, "/lab/odom", 1)
        fixture("navigator").create_publisher(
            GoalStatusArray, "/lab/navigate_to_pose/_action/status", 1
        )

        folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        snapshot = folder / "snapshot.json"
        result = subprocess.run(
            [sys.executable, "/check/ros2_probe.py", "/check/target.json", "-o", str(snapshot)],
            stdout=sys.stderr,
            timeout=20,
            check=False,
        )
        if snapshot.is_file():
            sys.stdout.buffer.write(snapshot.read_bytes())
        return result.returncode


if __name__ == "__main__":
    sys.exit(run(*sys.argv[1:]))

"""Loopback fixture only. Use a distinct test namespace and zero-valued motion messages."""

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from edge.collector_guard import digest, read

ROOT = Path(__file__).resolve().parents[1]
DOMAIN = 87


def prepare(folder):
    from nav2_triage.application.collector import prepare_task
    from scripts.compare_edge import PIN

    folder.mkdir(parents=True, exist_ok=False)

    def save(name, document):
        path = folder / name
        path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
        return path

    def example(name):
        data = (ROOT / "examples/collector" / name).read_text(encoding="utf-8")
        return json.loads(data.replace("/demo/", "/ea_fixture/").replace("amr-01", "test-87"))

    request = example("request.json")
    request["duration_s"] = 6
    request["roles"].remove("monitor")
    policy = example("policy.json")
    policy["domain_id"] = DOMAIN
    target = example("target.json")
    target["control_nodes"]["domain_id"] = DOMAIN
    receipt = prepare_task(
        save("request.json", request),
        save("target.json", target),
        save("policy.json", policy),
        None,
        folder / "task.json",
    )
    save("pins.json", {"task": receipt, "model": PIN})


def exercise(folder):
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise SystemExit("Start the fixture in a private network namespace with only loopback")
    if os.environ.get("ROS_LOCALHOST_ONLY") != "1" or os.environ.get("ROS_DOMAIN_ID") != str(
        DOMAIN
    ):
        raise SystemExit("Expected loopback domain 87")
    import rclpy
    from geometry_msgs.msg import Twist
    from nav_msgs.msg import Odometry
    from sensor_msgs.msg import LaserScan

    pins = read(folder / "pins.json")
    task = read(folder / "task.json")
    if task["duration_s"] != 6 or digest(task) != pins["task"]:
        raise SystemExit("Expected a fresh test assignment")
    rclpy.init(args=[])
    nodes = []

    def writer(name, cls, topic):
        node = rclpy.create_node(name, namespace="/ea_fixture", use_global_arguments=False)
        nodes.append(node)
        return node.create_publisher(cls, "/ea_fixture/" + topic, 10)

    try:
        streams = [
            writer("controller", Twist, "cmd_vel_nav"),
            writer("smoother", Twist, "cmd_vel_smoothed"),
            writer("monitor", Twist, "cmd_vel"),
        ]
        base = writer("base", Odometry, "odom")
        laser = writer("lidar", LaserScan, "scan")
        time.sleep(0.5)
        if any(p.get_subscription_count() for p in [*streams, base, laser]):
            raise SystemExit("Fixture requires unused topics")
        cmd = [
            sys.executable,
            "-m",
            "edge.record",
            str(folder / "task.json"),
            "--policy",
            str(folder / "policy.json"),
            "--task-sha256",
            pins["task"],
            "--edge-model",
            str(ROOT / "examples/edge/logit-v1.json"),
            "--edge-sha256",
            pins["model"],
            "-o",
            str(folder / "capture"),
        ]
        with subprocess.Popen(cmd, cwd=ROOT) as child:
            try:
                start = None
                deadline = time.monotonic() + 55
                frozen = None
                while child.poll() is None:
                    if time.monotonic() > deadline:
                        raise TimeoutError("Recorder did not exit")
                    if not laser.get_subscription_count():
                        time.sleep(0.05)
                        continue
                    now = time.monotonic()
                    if start is None:
                        start = now
                    t = now - start
                    stamp = nodes[0].get_clock().now().to_msg()
                    odom = Odometry()
                    odom.header.stamp = stamp
                    odom.header.frame_id = "odom"
                    odom.child_frame_id = "base_link"
                    base.publish(odom)
                    for p in streams:
                        p.publish(Twist())
                    if not 3.3 <= t < 4.5:
                        scan = LaserScan()
                        if 1.2 <= t < 2.3:
                            frozen = frozen or stamp
                            stamp = frozen
                        scan.header.stamp = stamp
                        scan.header.frame_id = "laser"
                        scan.range_min = 0.05
                        scan.range_max = 10.0
                        scan.angle_increment = 0.1
                        scan.angle_max = 0.2
                        scan.ranges = [2.0, 2.0, 2.0]
                        laser.publish(scan)
                    time.sleep(0.095)
                if child.returncode:
                    raise RuntimeError("Recorder failed")
            finally:
                if child.poll() is None:
                    child.terminate()
        side = read(folder / "capture/edge.json")
        print("Edge digest:", digest(side), "events:", side["alerts"])
        if side["failure"] or {a["kind"] for a in side["alerts"]} != {
            "header_repeated",
            "arrival_gap",
        }:
            raise RuntimeError("Missing fixture alert")
    finally:
        for node in nodes:
            node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    {"prepare": prepare, "exercise": exercise}[sys.argv[1]](Path(sys.argv[2]).resolve())

"""ROS observation process. Executed only by launch.sh inside the namespace."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from protocol import WINDOW_MS, digest, schedule


def sample(channel, msg):
    if channel == "grid":
        w, h = msg.info.width, msg.info.height
    elif channel == "raw":
        w, h = msg.metadata.size_x, msg.metadata.size_y
    elif channel == "grid_update":
        w, h = msg.width, msg.height
    else:
        w, h = msg.size_x, msg.size_y
    return [
        channel,
        msg.header.frame_id,
        getattr(msg, "x", 0),
        getattr(msg, "y", 0),
        w,
        h,
        list(msg.data),
    ]


def observe(trial, node, proc):
    import rclpy
    from map_msgs.msg import OccupancyGridUpdate
    from nav2_msgs.msg import Costmap, CostmapUpdate
    from nav_msgs.msg import OccupancyGrid
    from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy

    readers = []
    events = trial["events"]
    messages = []

    def join():
        qos = QoSProfile(
            depth=10,
            reliability=ReliabilityPolicy.RELIABLE,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
        )
        for channel, topic, kind in (
            ("grid", "/k7", OccupancyGrid),
            ("raw", "/k7_raw", Costmap),
            ("grid_update", "/k7_updates", OccupancyGridUpdate),
            ("raw_update", "/k7_raw_updates", CostmapUpdate),
        ):
            readers.append(
                node.create_subscription(
                    kind, topic, lambda msg, key=channel: messages.append(sample(key, msg)), qos
                )
            )
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.01)
            if (
                all(r.get_publisher_count() == 1 for r in readers)
                and command("poll") == [[1] * 4] * 2
            ):
                events.append({"join": [1] * 4})
                return
        raise TimeoutError("DDS endpoints did not match")

    def command(action):
        print(action, file=proc.stdin, flush=True)
        response = proc.stdout.readline()
        if not response.startswith("K7 "):
            raise RuntimeError("Publisher protocol error")
        return json.loads(response[3:])

    def publish(action):
        event = {"phase": action, "matches": command(action)}
        events.append(event)
        if not readers:
            join()
        start = time.monotonic_ns()
        while time.monotonic_ns() - start < WINDOW_MS * 1_000_000:
            rclpy.spin_once(node, timeout_sec=0.01)
        event["elapsed_ms"] = (time.monotonic_ns() - start) // 1_000_000
        event["samples"] = messages.copy()
        messages.clear()

    if trial["mode"] == "early":
        join()
    for action in ("initial", "delta", "resize"):
        publish(action)
    print("quit", file=proc.stdin, flush=True)
    if proc.wait(timeout=3):
        raise RuntimeError("Publisher failed to exit cleanly")


def one(trial):
    import rclpy
    from rclpy.utilities import get_rmw_implementation_identifier

    rclpy.init(args=[])
    trial["rmw"] = get_rmw_implementation_identifier()
    node = rclpy.create_node("k7_observer")
    with subprocess.Popen(
        ["build/" + trial["arm"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    ) as proc:
        try:
            observe(trial, node, proc)
        finally:
            if proc.poll() is None:
                proc.kill()
    node.destroy_node()
    rclpy.shutdown()


def batch():
    with Path("trials.jsonl").open("x") as out:
        for spec in schedule():
            print(spec, flush=True)
            trial = dict(spec, binary=digest(Path("build") / spec["arm"]), events=[])
            env = dict(os.environ, ROS_DOMAIN_ID=str(spec["domain"]))
            try:
                result = subprocess.run(
                    [sys.executable, "-B", "-s", "worker.py", json.dumps(trial)],
                    env=env,
                    stdout=subprocess.PIPE,
                    timeout=12,
                    check=True,
                )
                trial = json.loads(result.stdout)
            except (subprocess.SubprocessError, ValueError) as exc:
                trial["error"] = type(exc).__name__
            print(json.dumps(trial, separators=(",", ":")), file=out, flush=True)


if __name__ == "__main__":
    if os.getpid() == 1:
        batch()
    elif len(sys.argv) == 2 and os.getppid() == 1 and os.geteuid() == 0:
        trial = json.loads(sys.argv[1])
        try:
            one(trial)
        except Exception as exc:
            trial["error"] = str(exc)
        print(json.dumps(trial))
    else:
        raise SystemExit("Use the isolated launcher")

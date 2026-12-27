"""Namespace-only ROS mission driver. No expected verdicts or motion commands."""

import json
import os
import shutil
import socket
import sys
import time
from contextlib import ExitStack
from pathlib import Path

import rclpy
import rosbag2_py
from geometry_msgs.msg import TransformStamped, Twist
from lifecycle_msgs.srv import GetState
from nav2_msgs.action import NavigateToPose
from nav2_msgs.msg import CollisionMonitorState
from nav_msgs.msg import Odometry
from nav_msgs.msg import Path as Route
from rcl_interfaces.srv import GetParameters
from rclpy.action import ActionClient
from rclpy.serialization import serialize_message
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import LaserScan
from stack import start
from std_msgs.msg import String
from tf2_ros import StaticTransformBroadcaster

TOPICS = {
    "/raw_scan": LaserScan,
    "/scan": LaserScan,
    "/odom": Odometry,
    "/truth": Odometry,
    "/plan": Route,
    "/cmd_vel_smoothed": Twist,
    "/cmd_vel": Twist,
    "/collision_monitor_state": CollisionMonitorState,
    "/bench/event": String,
}


def frames(node):
    broadcaster = StaticTransformBroadcaster(node)
    transforms = []
    for parent, child, z in [("map", "odom", 0.0), ("base_link", "laser", 0.22)]:
        frame = TransformStamped()
        frame.header.frame_id = parent
        frame.child_frame_id = child
        frame.transform.translation.z = z
        frame.transform.rotation.w = 1.0
        transforms.append(frame)
    broadcaster.sendTransform(transforms)
    return broadcaster


class Mission:
    def __init__(self, node, bag, params):
        self.node = node
        self.bag = bag
        self.now = 0
        self.origin = None
        self.phase = "warmup"
        self.frozen = None
        self.seen = set()
        self.timeout_ms = params["timeout_ms"]
        self.freeze_end = 1200 + params["freeze_ms"]
        self.loss_start = self.freeze_end + 1500
        self.loss_end = self.loss_start + params["blackout_ms"]
        self.broadcaster = frames(node)
        self.relay = node.create_publisher(LaserScan, "/scan", 10)
        self.client = ActionClient(node, NavigateToPose, "navigate_to_pose")
        node.create_subscription(Clock, "/clock", self.clock, 10)
        for i, (topic, cls) in enumerate(TOPICS.items(), 1):
            typename = cls.__module__.split(".")[0] + "/msg/" + cls.__name__
            bag.create_topic(
                rosbag2_py.TopicMetadata(
                    id=i, name=topic, type=typename, serialization_format="cdr"
                )
            )
            if topic not in ("/scan", "/bench/event"):
                node.create_subscription(
                    cls, topic, lambda msg, key=topic: self.receive(key, msg), 100
                )

    def event(self, value):
        print(self.now, value)
        self.write("/bench/event", String(data=value))

    def clock(self, msg):
        now = msg.clock.sec * 10**9 + msg.clock.nanosec
        if now < self.now:
            raise RuntimeError("Simulation clock reset")
        self.now = now
        if self.origin is None:
            return
        ms = (now - self.origin) // 10**6
        for end, name in [
            (1200, "normal"),
            (self.freeze_end, "freeze"),
            (self.loss_start, "restore"),
            (self.loss_end, "blackout"),
            (35000, "resume"),
        ]:
            if ms < end:
                if name != self.phase:
                    self.phase = name
                    self.event(name)
                return
        raise TimeoutError("Mission timed out")

    def write(self, topic, msg):
        self.bag.write(topic, serialize_message(msg), self.now)

    def receive(self, topic, msg):
        if not self.now:
            return
        if topic not in self.seen:
            print(self.now, "ready", topic)
            self.seen.add(topic)
        if topic == "/cmd_vel" and self.origin is None and msg.linear.x > 0.04:
            self.origin = self.now
            self.phase = "normal"
            self.event(self.phase)
        self.write(topic, msg)
        if topic == "/raw_scan" and self.phase != "blackout":
            if self.phase == "freeze":
                if self.frozen is None:
                    self.frozen = msg.header.stamp
                msg.header.stamp = self.frozen
            self.relay.publish(msg)
            self.write("/scan", msg)

    def run(self, children):
        deadline = time.monotonic() + 91

        def wait(ready):
            while not ready():
                if any(child.poll() is not None for child in children):
                    raise RuntimeError("Simulation process exited early")
                if time.monotonic() > deadline:
                    raise TimeoutError(f"Mission stalled in {self.phase}, saw {self.seen}")
                rclpy.spin_once(self.node, timeout_sec=0.1)

        wait(
            lambda: (
                {"/raw_scan", "/odom", "/truth"} <= self.seen
                and self.client.server_is_ready()
                and self.relay.get_subscription_count() > 0
            )
        )
        for component in ("bt_navigator", "collision_monitor"):
            state = self.node.create_client(GetState, "/" + component + "/get_state")
            wait(state.service_is_ready)
            while True:
                if time.monotonic() > deadline:
                    raise TimeoutError("Lifecycle activation stalled")
                reply = state.call_async(GetState.Request())
                wait(reply.done)
                if reply.result().current_state.label == "active":
                    break
                tick = self.now
                wait(lambda then=tick: self.now - then > 200_000_000)
        reader = self.node.create_client(GetParameters, "/collision_monitor/get_parameters")
        wait(reader.service_is_ready)
        active = reader.call_async(GetParameters.Request(names=["source_timeout"]))
        wait(active.done)
        value = active.result().values[0].double_value
        if value != self.timeout_ms / 1000:
            raise RuntimeError("Unexpected active monitor timeout")
        Path("effective.json").write_text(json.dumps({"source_timeout": value}))
        warm = self.now
        wait(lambda: self.now - warm > 1_500_000_000)
        request = NavigateToPose.Goal()
        request.pose.header.frame_id = "map"
        request.pose.pose.position.x = 2.0
        request.pose.pose.orientation.w = 1.0
        self.event("goal")
        pending = self.client.send_goal_async(request)
        wait(pending.done)
        handle = pending.result()
        if not handle.accepted:
            raise RuntimeError("Goal rejected")
        result = handle.get_result_async()
        wait(result.done)
        self.event("result:" + str(result.result().status))
        finish = self.now
        wait(lambda: self.now - finish >= 800_000_000)
        self.event("end")


def main():
    if os.getpid() != 1 or {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise RuntimeError("Private namespace required")
    params = json.load(sys.stdin)
    with ExitStack() as stack:
        children = start(stack, params["timeout_ms"])
        rclpy.init(args=[])
        stack.callback(rclpy.shutdown)
        node = rclpy.create_node("mission_driver")
        stack.callback(node.destroy_node)
        writer = rosbag2_py.SequentialWriter()
        writer.open(
            rosbag2_py.StorageOptions(uri="bag", storage_id="mcap"),
            rosbag2_py.ConverterOptions("cdr", "cdr"),
        )
        stack.callback(writer.close)
        Mission(node, writer, params).run(children)
    (clip,) = Path("bag").glob("*.mcap")
    shutil.copyfile(clip, "mission.mcap")


if __name__ == "__main__":
    main()

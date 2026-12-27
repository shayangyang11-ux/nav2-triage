"""Real lifecycle-managed Nav2 process. No inferred or synthesized state messages."""

import json
import subprocess
import time
from pathlib import Path

import rclpy
import rosbag2_py
from geometry_msgs.msg import Twist
from lifecycle_msgs.srv import ChangeState
from nav2_msgs.msg import CollisionMonitorState
from rclpy.serialization import serialize_message
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import LaserScan

TOPICS = {
    "observation": "/bench/laser",
    "upstream": "/bench/request",
    "output": "/bench/command",
    "monitor": "/bench/state",
}
TYPES = {
    "observation": "sensor_msgs/msg/LaserScan",
    "upstream": "geometry_msgs/msg/Twist",
    "output": "geometry_msgs/msg/Twist",
    "monitor": "nav2_msgs/msg/CollisionMonitorState",
}


def stamp(target, ns):
    target.sec, target.nanosec = divmod(ns, 1_000_000_000)


class Monitor:
    def __init__(self, timeout_ns, stack):
        self.now = 0
        self.recording = False
        self.outputs = []
        self.states = []
        self.params = {
            "use_sim_time": True,
            "base_frame_id": "base_link",
            "base_shift_correction": False,
            "enable_stamped_cmd_vel": False,
            "cmd_vel_in_topic": TOPICS["upstream"],
            "cmd_vel_out_topic": TOPICS["output"],
            "state_topic": TOPICS["monitor"],
            "source_timeout": timeout_ns / 1e9,
            "stop_pub_timeout": 2.0,
            "observation_sources": ["scan"],
            "scan.type": "scan",
            "scan.topic": TOPICS["observation"],
            "polygons": ["Guard"],
            "Guard.type": "circle",
            "Guard.radius": 0.15,
            "Guard.action_type": "stop",
            "Guard.min_points": 1,
            "Guard.visualize": False,
        }
        args = ["/opt/ros/jazzy/lib/nav2_collision_monitor/collision_monitor", "--ros-args"]
        for name, value in self.params.items():
            args.extend(["-p", name + ":=" + json.dumps(value)])
        self.process = subprocess.Popen(args, stdin=subprocess.DEVNULL)
        stack.callback(self.stop)
        rclpy.init(args=[])
        stack.callback(rclpy.shutdown)
        node = self.node = rclpy.create_node("scan_trial")
        stack.callback(node.destroy_node)
        self.clock = node.create_publisher(Clock, "/clock", 10)
        self.scans = node.create_publisher(LaserScan, TOPICS["observation"], 10)
        self.requests = node.create_publisher(Twist, TOPICS["upstream"], 10)
        self.state_sub = node.create_subscription(
            CollisionMonitorState, TOPICS["monitor"], self.state, 10
        )
        self.out_sub = node.create_subscription(Twist, TOPICS["output"], self.response, 10)
        self.lifecycle = node.create_client(ChangeState, "/collision_monitor/change_state")
        self.wait(self.lifecycle.service_is_ready, "lifecycle service")
        self.transition(1)
        self.transition(3)
        self.wait(
            lambda: (
                all(
                    p.get_subscription_count() == 1 for p in (self.scans, self.clock, self.requests)
                )
                and self.state_sub.get_publisher_count() == 1
                and self.out_sub.get_publisher_count() == 1
            ),
            "ROS endpoints",
        )
        self.writer = rosbag2_py.SequentialWriter()
        self.writer.open(
            rosbag2_py.StorageOptions(uri="bag", storage_id="mcap"),
            rosbag2_py.ConverterOptions("cdr", "cdr"),
        )
        stack.callback(self.writer.close)
        for i, (role, topic) in enumerate(TOPICS.items(), 1):
            self.writer.create_topic(
                rosbag2_py.TopicMetadata(
                    id=i, name=topic, type=TYPES[role], serialization_format="cdr"
                )
            )

    def stop(self):
        self.process.terminate()
        try:
            self.process.wait(2)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()

    def transition(self, transition_id):
        request = ChangeState.Request()
        request.transition.id = transition_id
        future = self.lifecycle.call_async(request)
        self.wait(future.done, "lifecycle response")
        if not future.result().success:
            raise RuntimeError(f"Nav2 lifecycle transition {transition_id} rejected")

    def wait(self, ready, operation):
        deadline = time.monotonic() + 6
        while not ready():
            if self.process.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError(f"Nav2 unavailable during {operation}")
            rclpy.spin_once(self.node, timeout_sec=0.015)

    def drain(self, seconds):
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            rclpy.spin_once(self.node, timeout_sec=left)

    def write(self, role, msg):
        if self.recording:
            self.writer.write(TOPICS[role], serialize_message(msg), self.now)

    def state(self, msg):
        self.write("monitor", msg)
        self.states.append((self.now, msg.action_type, msg.polygon_name))

    def response(self, msg):
        self.write("output", msg)
        self.outputs.append(msg.linear.x)

    def set_time(self, tick):
        self.now = tick
        msg = Clock()
        stamp(msg.clock, tick)
        self.clock.publish(msg)
        self.drain(0.004)

    def scan(self, header, *, obstacle=False, relay=None):
        msg = LaserScan()
        stamp(msg.header.stamp, header)
        msg.header.frame_id = "base_link"
        msg.angle_min = -0.1
        msg.angle_max = 0.1
        msg.angle_increment = 0.1
        msg.range_min = 0.05
        msg.range_max = 10.0
        msg.ranges = [1.2, 0.1 if obstacle else 1.1, 1.2]
        if relay is not None:
            msg = relay.forward(msg)
        self.write("observation", msg)
        self.scans.publish(msg)
        self.drain(0.005)

    def request(self):
        msg = Twist()
        msg.linear.x = 0.2
        self.write("upstream", msg)
        before = len(self.outputs)
        self.requests.publish(msg)
        self.wait(lambda: len(self.outputs) > before, "velocity response")
        self.drain(0.035)
        if len(self.outputs) != before + 1:
            raise RuntimeError("Ambiguous velocity response")
        return self.outputs[-1]


def recording():
    (path,) = Path("bag").glob("*.mcap")
    return path

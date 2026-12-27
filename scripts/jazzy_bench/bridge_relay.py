"""Route real LaserScan messages through one trusted bridge inside the bench namespace."""

import time

import rclpy
from rclpy.executors import SingleThreadedExecutor
from rclpy.serialization import deserialize_message, serialize_message
from sensor_msgs.msg import LaserScan


class BridgeRelay:
    def __init__(self, module, stack):
        bridge = module.ScanBridge()
        stack.callback(bridge.destroy_node)
        io = rclpy.create_node("isolated_scan_relay")
        stack.callback(io.destroy_node)
        self.executor = SingleThreadedExecutor()
        stack.callback(self.executor.shutdown)
        self.executor.add_node(io)
        self.executor.add_node(bridge)
        self.messages = []
        self.raw = io.create_publisher(LaserScan, "/demo/raw_scan", 10)
        output = io.create_subscription(LaserScan, "/demo/scan", self.messages.append, 10)
        self.wait(
            lambda: (
                self.raw.get_subscription_count() == 1
                and output.get_publisher_count() == 1
                and bridge.output.get_subscription_count() == 1
                and bridge.subscription.get_publisher_count() == 1
            )
        )

    def wait(self, ready):
        end = time.monotonic() + 5
        while not ready():
            if time.monotonic() > end:
                raise RuntimeError("Bridge discovery or delivery timed out")
            self.executor.spin_once(timeout_sec=0.01)

    def forward(self, message):
        self.raw.publish(message)
        self.wait(lambda: self.messages)
        if len(self.messages) != 1:
            raise RuntimeError("Ambiguous bridge response")
        received = self.messages.pop()
        message.header.stamp = received.header.stamp
        # Compare at ROS wire precision. Python floats are wider than LaserScan float32.
        if deserialize_message(serialize_message(message), LaserScan) != received:
            raise RuntimeError("Bridge changed non-timestamp fields")
        return received

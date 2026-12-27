"""Isolated ROS 2 bench fixture. Negative control. Guessing acquisition times conceals genuinely expired data."""

from rclpy.node import Node
from sensor_msgs.msg import LaserScan


class ScanBridge(Node):
    def __init__(self):
        super().__init__("scan_bridge", namespace="/demo")
        self.previous = None
        self.output = self.create_publisher(LaserScan, "scan", 10)
        self.subscription = self.create_subscription(LaserScan, "raw_scan", self.forward, 10)

    def forward(self, msg: LaserScan):
        stamp = msg.header.stamp
        current = stamp.sec * 1_000_000_000 + stamp.nanosec
        if self.previous is not None and current <= self.previous:
            current = self.previous + 100_000_000
            stamp.sec, stamp.nanosec = divmod(current, 1_000_000_000)
        self.previous = current
        self.output.publish(msg)

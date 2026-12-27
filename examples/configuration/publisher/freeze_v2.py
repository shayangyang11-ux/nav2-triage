"""Isolated ROS 2 bench fixture. Negative control. A cache keyed only by frame name freezes acquisition time."""

from rclpy.node import Node
from sensor_msgs.msg import LaserScan


class ScanBridge(Node):
    def __init__(self):
        super().__init__("scan_bridge", namespace="/demo")
        self.stamps = {}
        self.output = self.create_publisher(LaserScan, "scan", 10)
        self.subscription = self.create_subscription(LaserScan, "raw_scan", self.forward, 10)

    def forward(self, msg: LaserScan):
        msg.header.stamp = self.stamps.setdefault(msg.header.frame_id, msg.header.stamp)
        self.output.publish(msg)

"""Synthetic ROS 2 source for static review only. Never loaded by the investigator."""

from rclpy.node import Node
from sensor_msgs.msg import LaserScan


class ScanBridge(Node):
    def __init__(self):
        super().__init__("scan_bridge", namespace="/demo")
        self.output = self.create_publisher(LaserScan, "scan", 10)
        self.subscription = self.create_subscription(LaserScan, "raw_scan", self.forward, 10)
        self.first_stamp = None

    def forward(self, msg: LaserScan):
        if self.first_stamp is None:
            self.first_stamp = msg.header.stamp
        msg.header.stamp = self.first_stamp
        self.output.publish(msg)

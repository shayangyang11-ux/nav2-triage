from rclpy.node import Node
from sensor_msgs.msg import LaserScan

from .routing import acquire as select_time


class LidarRelay(Node):
    def __init__(self):
        super().__init__("lidar_relay", namespace="/demo")
        self.stamps = {}
        self.out = self.create_publisher(LaserScan, "scan", 10)
        self.rx = self.create_subscription(LaserScan, "raw_scan", self.forward, 10)

    def forward(self, msg):
        msg.header.stamp = select_time(msg, self.stamps)
        self.out.publish(msg)

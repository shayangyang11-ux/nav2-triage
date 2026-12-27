"""Static example for launch-trace. The package is mapped by the operator."""

import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch_ros.actions import Node


def generate_launch_description():
    params = os.path.join(get_package_share_directory("demo_bringup"), "config", "monitor.yaml")
    overlay = os.path.join(get_package_share_directory("demo_bringup"), "config", "site.yaml")
    monitor = Node(
        package="nav2_collision_monitor",
        executable="collision_monitor",
        name="collision_monitor",
        namespace="/demo",
        parameters=[params, overlay, {"front.source_timeout": 0.8}],
    )
    return LaunchDescription([monitor])

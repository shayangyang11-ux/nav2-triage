"""Configure the installed Jazzy stack without modifying the system defaults."""

import subprocess
from pathlib import Path

import yaml

BRIDGE = [
    "/clock@rosgraph_msgs/msg/Clock[gz.msgs.Clock",
    "/tf@tf2_msgs/msg/TFMessage[gz.msgs.Pose_V",
    "/odom@nav_msgs/msg/Odometry[gz.msgs.Odometry",
    "/truth@nav_msgs/msg/Odometry[gz.msgs.Odometry",
    "/raw_scan@sensor_msgs/msg/LaserScan[gz.msgs.LaserScan",
    "/cmd_vel@geometry_msgs/msg/Twist]gz.msgs.Twist",
]


def configure(timeout_ms):
    params = yaml.safe_load(
        Path("/opt/ros/jazzy/share/nav2_bringup/params/nav2_params.yaml").read_text()
    )
    global_map = params["global_costmap"]["global_costmap"]["ros__parameters"]
    global_map.update(
        width=10,
        height=10,
        origin_x=-5.0,
        origin_y=-5.0,
        track_unknown_space=False,
        plugins=["obstacle_layer", "inflation_layer"],
    )
    global_map["obstacle_layer"]["scan"]["topic"] = "/raw_scan"
    local = params["local_costmap"]["local_costmap"]["ros__parameters"]
    local["voxel_layer"]["scan"]["topic"] = "/raw_scan"
    controller = params["controller_server"]["ros__parameters"]
    controller["progress_checker"].update(
        required_movement_radius=0.08, movement_time_allowance=20.0
    )
    controller["general_goal_checker"]["xy_goal_tolerance"] = 0.13
    controller["FollowPath"].update(vx_max=0.32, batch_size=700)
    monitor = params["collision_monitor"]["ros__parameters"]
    monitor.update(
        base_frame_id="base_link",
        base_shift_correction=False,
        source_timeout=timeout_ms / 1000,
        stop_pub_timeout=3.0,
        polygons=["Guard"],
        Guard={
            "type": "circle",
            "radius": 0.24,
            "action_type": "stop",
            "min_points": 1,
            "visualize": False,
        },
    )
    Path("nav2.yaml").write_text(yaml.safe_dump(params))


def start(stack, timeout_ms):
    configure(timeout_ms)
    children = []
    for cmd in (
        ["gz", "sim", "-s", "-r", "--headless-rendering", str(Path("corridor.sdf").resolve())],
        ["/opt/ros/jazzy/lib/ros_gz_bridge/parameter_bridge", *BRIDGE],
        [
            "ros2",
            "launch",
            "nav2_bringup",
            "navigation_launch.py",
            "use_sim_time:=True",
            "autostart:=True",
            "use_composition:=False",
            "log_level:=warn",
            "params_file:=" + str(Path("nav2.yaml").resolve()),
        ],
    ):
        child = subprocess.Popen(cmd, stdin=subprocess.DEVNULL)
        stack.callback(stop, child)
        children.append(child)
    return children


def stop(child):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=1)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()

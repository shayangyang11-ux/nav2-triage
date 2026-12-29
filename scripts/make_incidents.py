"""Generate the D01 synthetic MCAP cases. Message layouts follow ROS 2 Jazzy."""

import json
from pathlib import Path

from mcap.writer import CompressionType
from mcap_ros2.writer import Writer

ROOT = Path(__file__).resolve().parents[1] / "examples" / "incidents"
MS = 1_000_000
TICK = 100 * MS
TOPICS = {
    "upstream": "/demo/cmd_vel_nav",
    "smoothed": "/demo/cmd_vel_smoothed",
    "output": "/demo/cmd_vel",
    "odometry": "/demo/odom",
    "navigation": "/demo/navigate_to_pose/_action/status",
    "observation": "/demo/scan",
    "monitor": "/demo/collision_monitor_state",
}


def nested(name, fields):
    return "=" * 80 + "\nMSG: " + name + "\n" + fields + "\n"


TIME = nested("builtin_interfaces/Time", "int32 sec\nuint32 nanosec")
HEADER = nested("std_msgs/Header", "builtin_interfaces/Time stamp\nstring frame_id") + TIME
VECTOR = nested("geometry_msgs/Vector3", "float64 x\nfloat64 y\nfloat64 z")
TWIST = "geometry_msgs/Vector3 linear\ngeometry_msgs/Vector3 angular\n"
STAMPED_TWIST = (
    "std_msgs/Header header\ngeometry_msgs/Twist twist\n"
    + HEADER
    + nested("geometry_msgs/Twist", TWIST)
    + VECTOR
)
ODOM = (
    "std_msgs/Header header\nstring child_frame_id\ngeometry_msgs/PoseWithCovariance pose\n"
    "geometry_msgs/TwistWithCovariance twist\n"
    + HEADER
    + nested("geometry_msgs/PoseWithCovariance", "geometry_msgs/Pose pose\nfloat64[36] covariance")
    + nested(
        "geometry_msgs/Pose", "geometry_msgs/Point position\ngeometry_msgs/Quaternion orientation"
    )
    + nested("geometry_msgs/Point", "float64 x\nfloat64 y\nfloat64 z")
    + nested("geometry_msgs/Quaternion", "float64 x\nfloat64 y\nfloat64 z\nfloat64 w")
    + nested(
        "geometry_msgs/TwistWithCovariance", "geometry_msgs/Twist twist\nfloat64[36] covariance"
    )
    + nested("geometry_msgs/Twist", TWIST)
    + VECTOR
)
SCAN = (
    """std_msgs/Header header
float32 angle_min
float32 angle_max
float32 angle_increment
float32 time_increment
float32 scan_time
float32 range_min
float32 range_max
float32[] ranges
float32[] intensities
"""
    + HEADER
)
GOALS = (
    "action_msgs/GoalStatus[] status_list\n"
    + nested("action_msgs/GoalStatus", "action_msgs/GoalInfo goal_info\nint8 status")
    + nested(
        "action_msgs/GoalInfo", "unique_identifier_msgs/UUID goal_id\nbuiltin_interfaces/Time stamp"
    )
    + nested("unique_identifier_msgs/UUID", "uint8[16] uuid")
    + TIME
)


def header(t, frame):
    sec, ns = divmod(t, 1_000_000_000)
    return {"stamp": {"sec": sec, "nanosec": ns}, "frame_id": frame}


def twist(x):
    return {"linear": {"x": x, "y": 0, "z": 0}, "angular": {"x": 0, "y": 0, "z": 0}}


def build(path, *, stale, lateral=False, output_adapter=None, smoother=True, arbiter_stop=False):
    def command(speed):
        data = twist(speed)
        if lateral:
            data["linear"].update(x=0.0, y=speed)
        return data

    with path.open("wb") as stream:
        writer = Writer(stream, compression=CompressionType.NONE)
        velocity = writer.register_msgdef("geometry_msgs/msg/Twist", TWIST + VECTOR)
        output = writer.register_msgdef(*output_adapter[:2]) if output_adapter else velocity
        odometry = writer.register_msgdef("nav_msgs/msg/Odometry", ODOM)
        scan = writer.register_msgdef("sensor_msgs/msg/LaserScan", SCAN)
        action = writer.register_msgdef("action_msgs/msg/GoalStatusArray", GOALS)
        monitor = writer.register_msgdef(
            "nav2_msgs/msg/CollisionMonitorState", "uint8 action_type\nstring polygon_name\n"
        )
        for i in range(10, 25):
            t = i * TICK

            def send(role, schema, data, when, sequence=i):
                writer.write_message(
                    TOPICS[role], schema, data, log_time=when, publish_time=when, sequence=sequence
                )

            stamp = t - 40 * MS
            if stale:
                stamp = min(stamp, 1410 * MS)
            send(
                "observation",
                scan,
                {
                    "header": header(stamp, "laser"),
                    "angle_min": -0.1,
                    "angle_max": 0.1,
                    "angle_increment": 0.1,
                    "range_min": 0.05,
                    "range_max": 10.0,
                    "ranges": [
                        2.0,
                        0.2 if i >= 20 and not stale and not arbiter_stop else 2.0,
                        2.0,
                    ],
                    "intensities": [],
                },
                t - 20 * MS,
            )
            if i in (10, 19):
                send(
                    "navigation",
                    action,
                    {
                        "status_list": [
                            {
                                "goal_info": {
                                    "goal_id": {"uuid": [17] * 16},
                                    "stamp": {"sec": 0, "nanosec": 1},
                                },
                                "status": 2,
                            }
                        ]
                    },
                    t - 10 * MS,
                )
            if i == 20:
                send(
                    "monitor",
                    monitor,
                    {"action_type": 0, "polygon_name": ""}
                    if arbiter_stop
                    else {
                        "action_type": 1,
                        "polygon_name": "invalid source" if stale else "FrontStop",
                    },
                    t - 5 * MS,
                )
            send("upstream", velocity, command(0.4), t)
            if smoother:
                send("smoothed", velocity, command(0.4), t)
            speed = 0.4 if i < 20 else 0.0
            if arbiter_stop:
                writer.write_message(
                    "/demo/cmd_vel_mux",
                    velocity,
                    command(speed),
                    log_time=t,
                    publish_time=t,
                    sequence=i,
                )
            send(
                "output",
                output,
                output_adapter[2](speed, t) if output_adapter else command(speed),
                t,
            )
            send(
                "odometry",
                odometry,
                {
                    "header": header(t, "odom"),
                    "child_frame_id": "base_link",
                    "pose": {"pose": {"orientation": {"w": 1}}, "covariance": [0.0] * 36},
                    "twist": {"twist": command(0.4 if i < 21 else 0.0), "covariance": [0.0] * 36},
                },
                t,
            )
        writer.finish()


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    for case in ("protection", "stale", "uncertain"):
        recording = "stale.mcap" if case == "stale" else "protection.mcap"
        if case != "uncertain":
            build(ROOT / recording, stale=case == "stale")
        clocks = {
            "observation": {
                "domain": "simulation",
                "source": "recorder",
                "header_on_log_clock": True,
            }
        }
        if case == "uncertain":
            clocks["monitor"] = {"domain": "system", "source": "other_host"}
        manifest = {
            "schema_version": "1",
            "incident_id": "D01-" + case,
            "recording": recording,
            "window": {"start_ns": "1600000000", "end_ns": "2500000000"},
            "history_ns": "600000000",
            "clock_domain": "simulation",
            "role_clocks": clocks,
            "deployment": {
                "config_id": "synthetic-v1",
                "source_timeout_ns": "500000000",
                "stop_polygons": ["FrontStop"],
            },
            "topics": TOPICS,
        }
        (ROOT / f"{case}.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n"
        )


if __name__ == "__main__":
    main()

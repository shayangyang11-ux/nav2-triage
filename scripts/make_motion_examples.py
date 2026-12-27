"""Generate standalone interface demos. No physical chassis or simulator involved."""

import json
from pathlib import Path

from make_incidents import HEADER, ROOT, build, header, nested

OUT = Path(__file__).resolve().parents[1] / "examples" / "motion"
DRIVE = "float32 steering_angle\nfloat32 steering_angle_velocity\nfloat32 speed\nfloat32 acceleration\nfloat32 jerk"
VENDOR = "demo_robot_msgs/msg/ChassisRequest"


def steering(speed, t):
    return {
        "header": header(t, "base_link"),
        "drive": {
            "speed": speed,
            "steering_angle": 0.0 if speed else 0.28,
            "steering_angle_velocity": 0.0,
            "acceleration": 0.0,
            "jerk": 0.0,
        },
    }


def vendor(speed, _t):
    return {"speed_mm_s": round(speed * 1000), "angle_deg": 0.0 if speed else 16.0}


def manifest(name, recording, kind, source="measured", **kwargs):
    data = json.loads((ROOT / "protection.json").read_bytes())
    data.update(incident_id="motion-" + name, recording=recording + ".mcap")
    data["deployment"]["motion"] = dict(kinematics=kind, odometry_source=source, **kwargs)
    (OUT / f"{name}.json").write_text(
        json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n"
    )


def main():
    OUT.mkdir(exist_ok=True)
    build(OUT / "lateral.mcap", stale=False, lateral=True)
    build(
        OUT / "steering.mcap",
        stale=False,
        output_adapter=(
            "ackermann_msgs/msg/AckermannDriveStamped",
            "std_msgs/Header header\nackermann_msgs/AckermannDrive drive\n"
            + HEADER
            + nested("ackermann_msgs/AckermannDrive", DRIVE),
            steering,
        ),
    )
    build(
        OUT / "vendor.mcap",
        stale=False,
        output_adapter=(VENDOR, "int32 speed_mm_s\nfloat32 angle_deg\n", vendor),
    )
    manifest("mecanum", "lateral", "omnidirectional")
    manifest("wrong-profile", "lateral", "differential")
    manifest("open-loop", "lateral", "omnidirectional", "open_loop")
    manifest("ackermann", "steering", "ackermann")
    manifest(
        "vendor",
        "vendor",
        "ackermann",
        adapters=[
            dict(
                message_type=VENDOR,
                speed="speed_mm_s",
                steering_angle="angle_deg",
                linear_unit="mm/s",
                angular_unit="deg",
            )
        ],
    )


if __name__ == "__main__":
    main()

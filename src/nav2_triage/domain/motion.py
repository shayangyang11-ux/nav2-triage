"""Versioned, declarative command adapters. No module names or expressions."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from nav2_triage.domain.contracts import Contract

TWIST_TYPES = ("geometry_msgs/msg/Twist", "geometry_msgs/msg/TwistStamped")
ODOMETRY = "nav_msgs/msg/Odometry"
FieldPath = Annotated[
    str, Field(max_length=128, pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){0,5}$")
]
Kinematics = Literal["differential", "skid_steer", "omnidirectional", "ackermann"]


class CommandAdapter(Contract):
    message_type: Annotated[
        str, Field(pattern=r"^[a-z][a-z0-9_]*/msg/[A-Z][A-Za-z0-9]*$", max_length=128)
    ]
    speed: FieldPath
    lateral: FieldPath | None = None
    yaw_rate: FieldPath | None = None
    steering_angle: FieldPath | None = None
    linear_unit: Literal["m/s", "mm/s", "km/h"] = "m/s"
    angular_unit: Literal["rad", "deg"] = "rad"

    @model_validator(mode="after")
    def check_fields(self) -> Self:
        if (self.yaw_rate is None) == (self.steering_angle is None):
            raise ValueError("Map exactly one of yaw_rate or steering_angle")
        if self.steering_angle and self.lateral:
            raise ValueError("Steering commands cannot include lateral motion")
        fields = [f for f in (self.speed, self.lateral, self.yaw_rate, self.steering_angle) if f]
        if len(set(fields)) != len(fields):
            raise ValueError("Every command component must use a distinct field")
        return self


ACKERMANN = (
    CommandAdapter(
        message_type="ackermann_msgs/msg/AckermannDrive",
        speed="speed",
        steering_angle="steering_angle",
    ),
    CommandAdapter(
        message_type="ackermann_msgs/msg/AckermannDriveStamped",
        speed="drive.speed",
        steering_angle="drive.steering_angle",
    ),
)
RESERVED = {
    "tf2_msgs/msg/TFMessage",
    "rcl_interfaces/msg/Log",
    *TWIST_TYPES,
    ODOMETRY,
    *(a.message_type for a in ACKERMANN),
    "sensor_msgs/msg/LaserScan",
    "action_msgs/msg/GoalStatusArray",
    "nav2_msgs/msg/CollisionMonitorState",
}


class MotionProfile(Contract):
    version: Literal["motion/v1"] = "motion/v1"
    kinematics: Kinematics
    odometry_source: Literal["measured", "open_loop", "unknown"] = "unknown"
    adapters: Annotated[tuple[CommandAdapter, ...], Field(max_length=8)] = ()

    @model_validator(mode="after")
    def check_adapters(self) -> Self:
        names = set(RESERVED)
        for adapter in self.adapters:
            if adapter.message_type in names:
                raise ValueError("Reserved or duplicate command message type")
            names.add(adapter.message_type)
            if adapter.steering_angle and self.kinematics != "ackermann":
                raise ValueError("Steering commands require the ackermann profile")
            if (adapter.lateral is not None) != (self.kinematics == "omnidirectional"):
                raise ValueError("Map lateral velocity exactly for omnidirectional adapters")
        return self

    @property
    def mappings(self) -> tuple[CommandAdapter, ...]:
        return (*ACKERMANN, *self.adapters) if self.kinematics == "ackermann" else self.adapters

    @property
    def command_types(self) -> tuple[str, ...]:
        return (*TWIST_TYPES, *(a.message_type for a in self.mappings))

"""Project allowlisted numeric ROS fields to SI units without executing user code."""

from math import isfinite, radians

from nav2_triage.domain.evidence import SteeringCommand, Velocity
from nav2_triage.domain.motion import CommandAdapter


def _number(message: object, path: str) -> float:
    value = message
    for field in path.split("."):
        value = getattr(value, field)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise ValueError("Expected a finite numeric message field")
    return float(value)


def extract_command(message: object, adapter: CommandAdapter) -> SteeringCommand | Velocity:
    linear = {"m/s": 1.0, "mm/s": 0.001, "km/h": 1 / 3.6}[adapter.linear_unit]
    angular = radians(1.0) if adapter.angular_unit == "deg" else 1.0
    speed = _number(message, adapter.speed) * linear
    if adapter.steering_angle:
        return SteeringCommand(
            speed_m_s=speed, steering_angle_rad=_number(message, adapter.steering_angle) * angular
        )
    assert adapter.yaw_rate
    return Velocity(
        linear_x_m_s=speed,
        linear_y_m_s=_number(message, adapter.lateral) * linear if adapter.lateral else 0.0,
        angular_z_rad_s=_number(message, adapter.yaw_rate) * angular,
    )

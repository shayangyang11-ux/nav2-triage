"""Kinematics-specific constraints at the command boundary, never on measured slip."""

from math import hypot

from nav2_triage.domain.control_chain import COMMAND_ROLES
from nav2_triage.domain.evidence import Evidence
from nav2_triage.domain.incident import Role
from nav2_triage.domain.motion import MotionProfile
from nav2_triage.domain.verdict import Rules


def conflict(row: Evidence, profile: MotionProfile | None, rules: Rules) -> str | None:
    """A rejected request cannot establish a valid movement transition."""
    if row.role not in COMMAND_ROLES and row.role != Role.ODOMETRY:
        return None
    if row.role == Role.ODOMETRY:
        if profile and profile.odometry_source != "measured":
            return "unverified_odometry"
        return "invalid_drive_role" if row.sample.drive else None
    if row.sample.drive:
        if not profile or profile.kinematics != "ackermann" or row.sample.velocity:
            return "invalid_drive_role"
        return None
    v = row.sample.velocity
    if not v or not profile or profile.kinematics == "omnidirectional":
        return None
    if abs(v.linear_y_m_s) > rules.zero_linear_m_s:
        return "unsupported_lateral_command"
    if (
        profile.kinematics == "ackermann"
        and abs(v.linear_x_m_s) <= rules.zero_linear_m_s
        and abs(v.angular_z_rad_s) > rules.zero_angular_rad_s
    ):
        return "unsupported_pivot_command"
    return None


def stationary(row: Evidence, profile: MotionProfile | None, rules: Rules) -> bool | None:
    if conflict(row, profile, rules):
        return None
    if row.sample.drive:
        # A stopped vehicle can retain a steering angle. It is not a yaw rate.
        return abs(row.sample.drive.speed_m_s) <= rules.zero_linear_m_s
    value = row.sample.velocity
    if value is None:
        return None
    speed = hypot(value.linear_x_m_s, value.linear_y_m_s)
    if row.role != Role.ODOMETRY and profile and profile.kinematics != "omnidirectional":
        speed = abs(value.linear_x_m_s)
    return speed <= rules.zero_linear_m_s and abs(value.angular_z_rad_s) <= rules.zero_angular_rad_s

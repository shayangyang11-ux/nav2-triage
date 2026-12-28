"""Keep single-pair observations out of full-chain diagnosis and accuracy counts."""

from collections.abc import Callable
from pathlib import Path

from nav2_triage.application.ports import InputError
from nav2_triage.diagnostics.motion_review import transitions
from nav2_triage.domain.motion import ODOMETRY, TWIST_TYPES
from nav2_triage.domain.motion_review import MotionReview, Recording
from nav2_triage.domain.verdict import Rules

MotionReader = Callable[[Path, str | None, str | None], Recording]


def review_motion(
    path: Path, reader: MotionReader, command: str | None = None, odom: str | None = None
) -> MotionReview:
    if (command is None) != (odom is None) or (command is not None and command == odom):
        raise InputError(
            "invalid_motion_pair", "Specify distinct --command-topic and --odom-topic together"
        )
    recording = reader(path, command, odom)
    kinds = [t.message_type for t in recording.tracks if t.count and t.cdr]
    limits = ["control_order_unverified", "odometry_source_unverified", "no_root_cause"]
    count = sum(k in TWIST_TYPES for k in kinds)
    if count < 2:
        limits.append("single_command_topic" if count else "missing_command")
    if ODOMETRY not in kinds:
        limits.append("missing_odometry")
    rules = Rules()
    events = transitions(recording.commands, recording.odometry, rules)
    if command is not None and not events:
        limits.append("no_moving_to_quiet_command")
    return MotionReview(
        recording_sha256=recording.sha256,
        status="missing_tracks"
        if not count or ODOMETRY not in kinds
        else "inventory"
        if command is None
        else "reviewed",
        tracks=recording.tracks,
        command_topic=command,
        odom_topic=odom,
        rules=rules,
        limitations=tuple(limits),
        events=events,
    )

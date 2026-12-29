"""Inspect adjacent samples in physical order, without mixing streams or clock axes."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from nav2_triage.domain.control_chain import COMMAND_ROLES, Role
from nav2_triage.domain.evidence import Binding, SteeringCommand, Velocity, WindowScan
from nav2_triage.domain.motion import ODOMETRY, TWIST_TYPES
from nav2_triage.domain.stamp_integrity import (
    Anomaly,
    Axis,
    Components,
    StampFinding,
    StampWitness,
)


@dataclass(frozen=True, slots=True)
class Frame:
    index: int
    log: int
    header: int | None
    values: Components | None
    publish: int | None = None

    def witness(self, axis: Axis) -> StampWitness:
        ns = getattr(self, axis)
        return StampWitness(
            index=str(self.index), ns=str(ns) if ns is not None else None, values=self.values
        )


def components(value: Velocity | SteeringCommand | None) -> Components | None:
    if isinstance(value, SteeringCommand):
        return value.speed_m_s, value.steering_angle_rad
    if value is not None:
        return value.linear_x_m_s, value.linear_y_m_s, value.angular_z_rad_s
    return None


def audit(signal: str, frames: Iterable[Frame], axes: tuple[Axis, ...]) -> tuple[StampFinding, ...]:
    """Count all anomalies but retain only the first witness per axis and kind."""
    counts: Counter[tuple[Axis, Anomaly]] = Counter()
    witnesses: dict[tuple[Axis, Anomaly], tuple[Frame | None, Frame]] = {}
    previous: dict[Axis, Frame] = {}
    for frame in frames:
        for axis in axes:
            ns: int | None = getattr(frame, axis)
            prior = previous.get(axis)
            kind: Anomaly
            if ns is None or (axis != "log" and ns <= 0):
                kind = "invalid"
                prior = None
                previous.pop(axis, None)
            else:
                previous[axis] = frame
                if prior is None or ns > getattr(prior, axis):
                    continue
                if ns < getattr(prior, axis):
                    kind = "regression"
                elif prior.values is None or frame.values is None:
                    kind = "unknown"
                elif prior.values != frame.values:
                    kind = "changed"
                else:
                    kind = "repeated"
            counts[axis, kind] += 1
            witnesses.setdefault((axis, kind), (prior, frame))
    return tuple(
        StampFinding(
            signal=signal,
            axis=axis,
            kind=kind,
            count=counts[axis, kind],
            before=a.witness(axis) if a else None,
            after=b.witness(axis),
        )
        for (axis, kind), (a, b) in witnesses.items()
    )


def motion_stamps(bindings: tuple[Binding, ...], scan: WindowScan) -> tuple[StampFinding, ...]:
    types = {c.channel_id: c.message_type for c in scan.inspection.channels}
    results: list[StampFinding] = []
    for binding in bindings:
        channel = binding.channel_id
        if channel is None or binding.role not in COMMAND_ROLES | {Role.ODOMETRY}:
            continue
        samples = [s for s in scan.samples if s.channel_id == channel]
        axes: tuple[Axis, ...] = ("log", "publish")
        if (
            types.get(channel) in (TWIST_TYPES[1], ODOMETRY)
            or binding.clock.header_on_log_clock
            or any(s.header_ns is not None for s in samples)
        ):
            axes += ("header",)
        frames = (
            Frame(
                s.ordinal,
                int(s.log_ns),
                int(s.header_ns) if s.header_ns is not None else None,
                components(s.drive or s.velocity),
                int(s.publish_ns),
            )
            for s in samples
        )
        results.extend(audit(binding.role.value, frames, axes))
    return tuple(results)

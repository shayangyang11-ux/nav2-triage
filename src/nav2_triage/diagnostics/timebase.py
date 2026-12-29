"""Fail closed on incomparable axes. File order is only used to detect regressions."""

from itertools import pairwise

from nav2_triage.diagnostics.stamp_integrity import motion_stamps
from nav2_triage.domain.evidence import (
    Binding,
    Cadence,
    ClockCheck,
    Evidence,
    Preflight,
    WindowScan,
)
from nav2_triage.domain.incident import Role


def _cadence(binding: Binding, times: list[int], end: int, comparable: bool) -> Cadence:
    gap = None
    tail = None
    if comparable and times:
        tail = str(end - times[-1])
        if len(times) > 1:
            gap = str(max(b - a for a, b in pairwise(times)))
    return Cadence(
        role=binding.role,
        duplicate_log_count=len(times) - len(set(times)),
        largest_event_gap_ns=gap,
        last_to_window_end_ns=tail,
    )


def check_clock(bindings: tuple[Binding, ...], scan: WindowScan) -> ClockCheck:
    active = [b for b in bindings if b.event_count or b.history_count]
    channels = {b.channel_id: b for b in active}
    blockers: set[str] = set()
    if sum(b.event_count > 0 for b in active) < 2:
        blockers.add("insufficient_event_roles")
    if any(b.clock.domain == "unknown" for b in active):
        blockers.add("unknown_domain")
    if len({b.clock.domain for b in active}) > 1:
        blockers.add("mixed_domains")
    if len({b.clock.source for b in active}) > 1:
        blockers.add("multiple_sources")
    for binding in active:
        if binding.channel_id in scan.log_regressions:
            blockers.add(f"log_regression:{binding.role.value}")
    last: dict[tuple[int, str], int] = {}
    previous_log: dict[tuple[str, str], int] = {}
    window = scan.inspection.window
    event_times: dict[int, list[int]] = {}
    for sample in scan.samples:
        binding = channels.get(sample.channel_id)
        if binding is None:
            continue
        stamp = int(sample.log_ns)
        if stamp >= int(window.start_ns):
            event_times.setdefault(sample.channel_id, []).append(stamp)
        axis = (binding.clock.domain, binding.clock.source)
        if stamp < previous_log.get(axis, stamp):
            blockers.add("nonmonotonic_record_order")
        previous_log[axis] = stamp
        for label, value, declared in (
            ("publish", sample.publish_ns, binding.clock.publish_on_log_clock),
            ("header", sample.header_ns, binding.clock.header_on_log_clock),
        ):
            # TFMessage has per-transform stamps, not a message-level header.
            if label == "header" and binding.role in (Role.TF, Role.TF_STATIC):
                continue
            if value is None or int(value) <= 0:
                if declared:
                    blockers.add(f"invalid_{label}:{binding.role.value}")
                continue
            key = (sample.channel_id, label)
            if int(value) < last.get(key, 0):
                blockers.add(f"{label}_regression:{binding.role.value}")
            last[key] = int(value)
    findings = motion_stamps(bindings, scan)
    for f in findings:
        if f.axis == "log" and f.kind in ("changed", "unknown"):
            blockers.add(f"log_value_conflict:{f.signal}")
    return ClockCheck(
        stamp_findings=findings,
        comparable=not blockers,
        blockers=tuple(sorted(blockers)),
        roles=tuple(b.role for b in active),
        cadence=tuple(
            _cadence(b, event_times.get(b.channel_id, []), int(window.end_ns), not blockers)
            for b in active
            if b.channel_id is not None
        ),
    )


def elapsed_ns(report: Preflight, earlier: Evidence, later: Evidence) -> int:
    """Signed interval on a verified recording axis only. Equal timestamps give no order."""
    if not report.clock.comparable:
        raise ValueError("Time comparison blocked by preflight")
    for observation in (earlier, later):
        if (
            observation.run_id != report.run_id
            or observation.input_sha256 != report.input_sha256
            or observation.role not in report.clock.roles
            or observation not in report.evidence
        ):
            raise ValueError("Evidence does not belong to this preflight")
    return int(later.sample.log_ns) - int(earlier.sample.log_ns)

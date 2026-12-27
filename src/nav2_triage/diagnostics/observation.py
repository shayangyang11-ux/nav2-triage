"""Correlate a monitor transition with an independently recorded LaserScan."""

from itertools import pairwise

from nav2_triage.diagnostics.configuration import effective_timeout, review_parameters
from nav2_triage.domain.evidence import Preflight
from nav2_triage.domain.incident import Role
from nav2_triage.domain.verdict import Observation, Rules


def inspect_observation(report: Preflight, anchor: int | None, rules: Rules) -> Observation:
    if not report.clock.comparable or anchor is None:
        return Observation(
            state="blocked",
            evidence_ids=tuple(
                e.evidence_id
                for e in report.evidence
                if e.role in (Role.MONITOR, Role.OBSERVATION) and e.phase == "event"
            ),
        )
    tolerance = int(rules.alignment_ns)
    events = [
        e
        for e in report.evidence
        if e.role == Role.MONITOR and abs(int(e.sample.log_ns) - anchor) <= tolerance
    ]
    refs = tuple(e.evidence_id for e in events)
    if len(events) > 1 or (events and events[0].sample.monitor is None):
        return Observation(state="uncertain", issue="ambiguous_monitor", evidence_ids=refs)
    monitor = events[0].sample.monitor if events else None
    at = int(events[0].sample.log_ns) if events else anchor
    scans = [
        e for e in report.evidence if e.role == Role.OBSERVATION and int(e.sample.log_ns) <= at
    ]
    if not scans:
        return Observation(
            state="missing", monitor=monitor, issue="no_prior_scan", evidence_ids=refs
        )
    last = scans[-1]
    refs += (last.evidence_id,)
    if len(scans) > 1 and scans[-2].sample.log_ns == last.sample.log_ns:
        return Observation(
            state="uncertain",
            monitor=monitor,
            issue="ambiguous_scan",
            evidence_ids=(*refs, scans[-2].evidence_id),
        )
    scan = last.sample.scan
    spec = report.deployment.investigation if report.deployment else None
    if spec and scan and last.sample.scan_frame_matches is not True:
        return Observation(
            state="uncertain", monitor=monitor, issue="scan_frame_mismatch", evidence_ids=refs
        )
    header = last.sample.header_ns
    if not scan or not last.clock.header_on_log_clock or not header or int(header) <= 0:
        return Observation(
            state="uncertain", monitor=monitor, issue="unverified_scan_time", evidence_ids=refs
        )
    if int(header) > int(last.sample.log_ns) or int(last.sample.log_ns) == at:
        return Observation(
            state="uncertain", monitor=monitor, issue="scan_order_unclear", evidence_ids=refs
        )
    age = at - int(header)
    review = review_parameters(report, monitor)
    timeout = effective_timeout(report, review)
    issue: str | None = None
    state = "uncertain"
    if review and review.status in ("missing", "conflict"):
        issue = "configuration_unverified"
    elif timeout is None:
        issue = "missing_timeout"
    elif not int(timeout):
        state = "disabled"
        issue = "timeout_disabled"
    elif at - int(last.sample.log_ns) > int(rules.max_gap_ns):
        issue = "scan_recording_gap"
    elif age > int(timeout) + tolerance:
        # Silence alone cannot demonstrate a sensor fault. Demand actual prehistory.
        cutoff = at - int(timeout)
        prior = next(
            (i for i in reversed(range(len(scans))) if int(scans[i].sample.log_ns) <= cutoff), None
        )
        if prior is None:
            issue = "insufficient_scan_history"
        else:
            history = scans[prior:]
            refs += tuple(e.evidence_id for e in history[:-1])
            if spec and any(e.sample.scan_frame_matches is not True for e in history):
                issue = "scan_frame_mismatch"
            elif any(not e.sample.scan for e in history) or any(
                int(b.sample.log_ns) - int(a.sample.log_ns) > int(rules.max_gap_ns)
                for a, b in pairwise(history)
            ):
                issue = "scan_recording_gap"
            else:
                state = "stale"
    elif age + tolerance < int(timeout):
        state = "fresh"
    else:
        issue = "near_timeout_threshold"
    return Observation(
        state=state,
        monitor=monitor,
        scan_age_ns=str(age),
        nearest_m=scan.nearest_m,
        issue=issue,
        evidence_ids=refs,
    )

"""Bounded follow-ups at the monitor event. Log time is not execution time."""

from dataclasses import dataclass
from typing import Literal

from nav2_triage.domain.evidence import Evidence, Preflight
from nav2_triage.domain.incident import Role
from nav2_triage.domain.verdict import Observation, Rules

Signal = Literal[
    "tf_error_nearby",
    "no_matching_log",
    "frame_unverified",
    "first_after_event",
    "repeated_stamp",
    "advancing_stamp",
    "history_unclear",
]


@dataclass(frozen=True, slots=True)
class Finding:
    signal: Signal
    rows: tuple[Evidence, ...]


def _tf_log(report: Preflight, event: Evidence, prior: list[Evidence], rules: Rules) -> Finding:
    at = int(event.sample.log_ns)
    if not prior or prior[-1].sample.scan_frame_matches is not True:
        return Finding("frame_unverified", (event, *prior[-1:]))
    last = prior[-1]
    if int(last.sample.log_ns) >= at or (
        len(prior) > 1 and prior[-2].sample.log_ns == last.sample.log_ns
    ):
        return Finding("frame_unverified", (event, *prior[-2:]))
    candidates = nearby_logs(report, at, rules)
    for row in reversed(candidates):
        if row.sample.tf_log_match:
            return Finding("tf_error_nearby", (event, last, row))
    return Finding("no_matching_log", (event, last, *candidates[-1:]))


def nearby_logs(report: Preflight, at: int, rules: Rules) -> list[Evidence]:
    return [
        e
        for e in report.evidence
        if e.role == Role.ROSOUT
        and e.sample.tf_log_match is not None
        and 0 < at - int(e.sample.log_ns) <= int(rules.alignment_ns)
    ]


def _history(event: Evidence, prior: list[Evidence], scans: list[Evidence]) -> Finding:
    if not prior and scans and scans[0].sample.scan and scans[0].sample.scan_frame_matches:
        return Finding("first_after_event", (event, scans[0]))
    recent = prior[-3:]
    rows = (event, *recent)
    times = [int(e.sample.log_ns) for e in recent]
    stamps = [int(e.sample.header_ns or "0") for e in recent]
    if (
        len(recent) == 3
        and len(set(times)) == 3
        and times[-1] < int(event.sample.log_ns)
        and all(
            e.sample.scan and e.sample.scan_frame_matches and e.clock.header_on_log_clock
            for e in recent
        )
        and all(0 < stamp <= t for stamp, t in zip(stamps, times, strict=True))
    ):
        if len(set(stamps)) == 1:
            return Finding("repeated_stamp", rows)
        if stamps[0] < stamps[1] < stamps[2]:
            return Finding("advancing_stamp", rows)
    return Finding("history_unclear", rows)


def inspect_followup(report: Preflight, obs: Observation, rules: Rules, *, tf: bool) -> Finding:
    if (
        not obs.monitor
        or obs.monitor.action_type != 1
        or obs.monitor.polygon_name != "invalid source"
    ):
        raise ValueError("Follow-up requires a unique invalid source event")
    event = next(e for e in report.evidence if e.evidence_id == obs.evidence_ids[0])
    scans = [e for e in report.evidence if e.role == Role.OBSERVATION]
    prior = [e for e in scans if int(e.sample.log_ns) <= int(event.sample.log_ns)]
    return _tf_log(report, event, prior, rules) if tf else _history(event, prior, scans)

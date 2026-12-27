"""A local counterfactual at a recorded monitor event, restricted to pre-event evidence."""

from itertools import pairwise
from typing import Literal, Self

from pydantic import Field, model_validator

from nav2_triage.application.experiments.comparison import advance_repeats
from nav2_triage.application.experiments.contracts import MAX_SCANS, TimingInput
from nav2_triage.application.parameter_diff import Assessment
from nav2_triage.diagnostics.followup import inspect_followup
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest, Evidence, Preflight
from nav2_triage.domain.incident import Nanoseconds, Role, Window
from nav2_triage.domain.verdict import Rules


class Frame(Contract):
    evidence_id: Digest
    ordinal: int = Field(ge=0)
    arrival_ns: Nanoseconds
    header_ns: Nanoseconds


class StampCheck(Contract):
    scope: Literal["event_time_model_only"] = "event_time_model_only"
    event_ns: Nanoseconds
    monitor_id: Digest
    frames: tuple[Frame, ...] = Field(min_length=1, max_length=5)
    age_ns: Nanoseconds
    arrival_gap_ns: Nanoseconds
    timeout_ns: Nanoseconds
    same_stamp_count: int = Field(ge=1, le=MAX_SCANS)
    modeled_age_ns: Nanoseconds | None
    tf_log_id: Digest | None
    result: Literal[
        "repeat_explains_age",
        "repeat_insufficient",
        "arrival_gap",
        "clock_regression",
        "missing_anchor",
        "no_repeat",
    ]

    @model_validator(mode="after")
    def validate_event(self) -> Self:
        last = self.frames[-1]
        event, limit = int(self.event_ns), int(self.timeout_ns)
        if (
            not 0 < limit < int(self.age_ns)
            or event - int(last.header_ns) != int(self.age_ns)
            or event - int(last.arrival_ns) != int(self.arrival_gap_ns)
            or any(not 0 < int(f.header_ns) <= int(f.arrival_ns) < event for f in self.frames)
            or any(int(a.arrival_ns) >= int(b.arrival_ns) for a, b in pairwise(self.frames))
        ):
            raise ValueError("Inconsistent event timeline")
        if self.result in ("repeat_explains_age", "repeat_insufficient"):
            if (
                self.same_stamp_count < 3
                or len(self.frames) < 4
                or not self.modeled_age_ns
                or self.frames[0].header_ns == last.header_ns
                or any(f.header_ns != last.header_ns for f in self.frames[1:])
                or int(self.modeled_age_ns)
                != int(self.arrival_gap_ns) + int(self.frames[1].arrival_ns) - int(last.header_ns)
                or (int(self.modeled_age_ns) <= limit) != (self.result == "repeat_explains_age")
            ):
                raise ValueError("Inconsistent repeat control")
        elif self.modeled_age_ns is not None:
            raise ValueError("No counterfactual for ambiguous evidence")
        return self


def check_stamps(report: Preflight, side: Assessment, rules: Rules) -> StampCheck | None:
    obs, timeout = side.observation, side.review.timeout_ns
    if (
        not report.clock.comparable
        or not timeout
        or int(timeout) <= 0
        or obs.state != "stale"
        or not obs.monitor
        or obs.monitor.action_type != 1
        or obs.monitor.polygon_name != "invalid source"
        or len(obs.evidence_ids) < 2
    ):
        return None
    event = next(
        (
            e
            for e in report.evidence
            if e.evidence_id == obs.evidence_ids[0]
            and e.role == Role.MONITOR
            and e.phase == "event"
        ),
        None,
    )
    if not event or event.sample.quality_flags:
        return None
    at = int(event.sample.log_ns)
    scans: list[Evidence] = []
    pairs: list[tuple[str, str]] = []
    for e in report.evidence:
        s = e.sample
        if e.role != Role.OBSERVATION or int(s.log_ns) > at:
            continue
        if (
            len(scans) >= MAX_SCANS
            or not e.clock.header_on_log_clock
            or not s.header_ns
            or not s.scan
            or not s.scan.valid_count
            or s.quality_flags
            or s.scan_frame_matches is not True
            or int(s.log_ns) == at
        ):
            return None
        pairs.append((s.log_ns, s.header_ns))
        scans.append(e)
    if not scans or scans[-1].evidence_id != obs.evidence_ids[1]:
        return None
    try:
        data = TimingInput(
            window=Window(start_ns=report.window.start_ns, end_ns=str(at + 1)),
            tick_ms=10,
            timeout_ns=timeout,
            scans=tuple(pairs),
        )
    except ValueError:
        return None
    gap = at - int(pairs[-1][0])
    age = at - int(pairs[-1][1])
    if str(age) != obs.scan_age_ns or age <= int(timeout):
        return None
    history = inspect_followup(report, obs, rules, tf=False)
    tf = inspect_followup(report, obs, rules, tf=True)
    first = len(scans) - 1
    while first and pairs[first - 1][1] == pairs[-1][1]:
        first -= 1
    candidate, _, backwards = advance_repeats(data)
    modeled = None
    if backwards:
        result = "clock_regression"
    elif gap > int(timeout) or any(
        int(pairs[i][0]) - int(pairs[i - 1][0]) > int(timeout) for i in range(first + 1, len(scans))
    ):
        result = "arrival_gap"
    elif history.signal != "repeated_stamp":
        result = "no_repeat"
    elif first == 0:
        result = "missing_anchor"
    else:
        modeled = str(at - int(candidate.scans[-1][1]))
        result = "repeat_explains_age" if int(modeled) <= int(timeout) else "repeat_insufficient"
    # Keep the transition and last three physical locators even for long repeat runs.
    indices = sorted({max(0, first - 1), first, *range(max(0, len(scans) - 3), len(scans))})
    frames = tuple(
        Frame(
            evidence_id=scans[i].evidence_id,
            ordinal=scans[i].sample.ordinal,
            arrival_ns=pairs[i][0],
            header_ns=pairs[i][1],
        )
        for i in indices
    )
    return StampCheck(
        event_ns=str(at),
        monitor_id=event.evidence_id,
        frames=frames,
        age_ns=str(age),
        arrival_gap_ns=str(gap),
        timeout_ns=timeout,
        same_stamp_count=len(scans) - first,
        modeled_age_ns=modeled,
        tf_log_id=tf.rows[-1].evidence_id if tf.signal == "tf_error_nearby" else None,
        result=result,
    )

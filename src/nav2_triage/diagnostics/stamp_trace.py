"""Walk observed header repetitions upstream. No interpolation or implicit clock conversion."""

from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass
from itertools import pairwise

from nav2_triage.domain.control_chain import DEFAULT_CHAIN, EDGES, Role
from nav2_triage.domain.evidence import Evidence, Preflight
from nav2_triage.domain.stamp_trace import (
    CommandFrame,
    Outcome,
    StagePair,
    StampPath,
    StampTrace,
    Trigger,
)
from nav2_triage.domain.verdict import Rules

Pair = tuple[Evidence, Evidence]


@dataclass(frozen=True)
class Track:
    rows: list[Evidence]
    times: list[int]
    ties: set[int]


def _track(rows: list[Evidence]) -> Track:
    times = [int(e.sample.log_ns) for e in rows]
    return Track(rows, times, {a for a, b in pairwise(times) if a == b})


def _changed(a: Evidence, b: Evidence) -> bool | None:
    left = a.sample.drive or a.sample.velocity
    right = b.sample.drive or b.sample.velocity
    if left is None or right is None or type(left) is not type(right):
        return None
    return left != right


def _trigger(a: Evidence, b: Evidence) -> Trigger | None:
    if b.phase != "event":
        return None
    x, y = a.sample, b.sample
    if int(y.log_ns) < int(x.log_ns):
        return "log_regression"
    if x.log_ns == y.log_ns and _changed(a, b) is not False:
        return "log_conflict"
    if 0 < int(y.publish_ns) < int(x.publish_ns):
        return "publish_regression"
    if x.header_ns and y.header_ns and min(int(x.header_ns), int(y.header_ns)) > 0:
        if int(y.header_ns) < int(x.header_ns):
            return "header_regression"
        if x.header_ns == y.header_ns:
            changed = _changed(a, b)
            return "unknown" if changed is None else "changed" if changed else "repeated"
    return None


def _frame(e: Evidence) -> CommandFrame:
    s = e.sample
    return CommandFrame(
        evidence_id=e.evidence_id, ordinal=s.ordinal, log_ns=s.log_ns, header_ns=s.header_ns
    )


def _stage(a: Evidence, b: Evidence) -> StagePair:
    return StagePair(
        role=a.role,
        first=_frame(a),
        second=None if a is b else _frame(b),
        motion_changed=None if a is b else _changed(a, b),
    )


def _check(pair: Pair, track: Track, gap: int) -> Outcome | None:
    a, b = pair
    start, end = int(a.sample.log_ns), int(b.sample.log_ns)
    if start in track.ties or end in track.ties or end < start:
        return "ambiguous_order"
    if end - start > gap:
        return "sample_gap"
    for e in pair:
        s = e.sample
        if s.header_ns is None or int(s.header_ns) <= 0:
            return "missing_header"
        if s.quality_flags or (not s.drive and not s.velocity):
            return "invalid_motion"
        if not e.clock.header_on_log_clock:
            return "unverified_header_clock"
        if int(s.header_ns) > int(s.log_ns):
            return "future_header"
    if _changed(a, b) is None:
        return "invalid_motion"
    return None


def _prior(track: Track, pair: Pair, gap: int) -> tuple[Pair | None, Outcome | None]:
    """Latest preceding records only. Reject ties, missing coverage and intervening inputs."""
    if not track.rows:
        return None, "missing_stage"
    t0, t1 = int(pair[0].sample.log_ns), int(pair[1].sample.log_ns)
    i, j = bisect_left(track.times, t0), bisect_left(track.times, t1)
    if (i < len(track.times) and track.times[i] == t0) or (
        j < len(track.times) and track.times[j] == t1
    ):
        return None, "ambiguous_order"
    if not i:
        return None, "insufficient_history"
    if j - i > 1:
        return None, "multiple_inputs"
    selected = track.rows[i - 1], track.rows[j - 1]
    if t0 - track.times[i - 1] > gap or t1 - track.times[j - 1] > gap:
        return selected, "sample_gap"
    return selected, _check(selected, track, gap)


def _walk(
    roles: tuple[Role, ...], tracks: dict[Role, Track], pair: Pair, gap: int, comparable: bool
) -> tuple[Outcome, Role, list[Pair]]:
    role = pair[0].role
    path = [pair]
    if not comparable:
        return "clock_blocked", role, path
    if issue := _check(pair, tracks[role], gap):
        return issue, role, path
    stamp = pair[0].sample.header_ns
    for previous in reversed(roles[: roles.index(role)]):
        inputs, issue = _prior(tracks[previous], pair, gap)
        if inputs:
            path.append(inputs)
        if issue or not inputs:
            return issue or "missing_stage", previous, path
        first, last = inputs
        if first.sample.header_ns != stamp:
            return "different_stamp", previous, path
        if first is last:
            return "single_input", previous, path
        if last.sample.header_ns != stamp:
            return "downstream_repeat", previous, path
        pair = inputs
    return "input_repeat", Role.UPSTREAM, path


def trace_stamps(report: Preflight, rules: Rules) -> StampTrace:
    """Group independent adjacent-pair comparisons, retaining one complete path per outcome."""
    chain = report.deployment.control_chain if report.deployment else DEFAULT_CHAIN
    roles = chain[:-1]  # Feedback does not forward command stamps.
    tracks = {r: _track([e for e in report.evidence if e.role == r]) for r in roles}
    gap = int(rules.max_gap_ns)
    counts: Counter[tuple[Role, Trigger, Outcome, Role]] = Counter()
    examples: dict[tuple[Role, Trigger, Outcome, Role], list[Pair]] = {}
    for role in reversed(roles):
        for a, b in pairwise(tracks[role].rows):
            trigger = _trigger(a, b)
            if trigger is None:
                continue
            outcome, checked, path = _walk(roles, tracks, (a, b), gap, report.clock.comparable)
            key = role, trigger, outcome, checked
            counts[key] += 1
            examples.setdefault(key, path)
    paths = tuple(
        StampPath(
            signal=role,
            trigger=kind,
            outcome=outcome,
            checked_role=checked,
            divergence=EDGES[checked, path[-2][0].role] if outcome == "downstream_repeat" else None,
            count=counts[role, kind, outcome, checked],
            stages=tuple(_stage(a, b) for a, b in reversed(path)),
        )
        for (role, kind, outcome, checked), path in sorted(
            examples.items(), key=lambda x: (x[0][1] == "repeated", x[0][1] == "changed")
        )
    )
    return StampTrace(
        run_id=report.run_id,
        input_sha256=report.input_sha256,
        comparable=report.clock.comparable,
        blockers=report.clock.blockers,
        command_roles=roles,
        max_gap_ns=rules.max_gap_ns,
        paths=paths,
    )

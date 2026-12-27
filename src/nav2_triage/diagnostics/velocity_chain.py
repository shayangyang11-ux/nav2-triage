"""Single-stop recognition over the motion signals of one robot."""

from itertools import pairwise

from nav2_triage.diagnostics.motion import conflict, stationary
from nav2_triage.domain.control_chain import DEFAULT_CHAIN, EDGES
from nav2_triage.domain.evidence import Evidence, Preflight
from nav2_triage.domain.incident import Role
from nav2_triage.domain.verdict import Boundary, Motion, Rules


def _trace(role: Role, rows: list[Evidence], report: Preflight, rules: Rules) -> Motion:
    event = [e for e in rows if e.phase == "event"]
    if not event:
        return Motion(role=role, state="missing")
    ids = tuple(e.evidence_id for e in event)
    profile = report.deployment.motion if report.deployment else None
    if not report.clock.comparable or any(conflict(e, profile, rules) for e in event):
        return Motion(role=role, state="blocked", evidence_ids=ids)
    stamps = [int(e.sample.log_ns) for e in event]
    start, end = int(report.window.start_ns), int(report.window.end_ns)
    gap = max([stamps[0] - start, end - stamps[-1], *(b - a for a, b in pairwise(stamps))])
    limit = int(rules.max_gap_ns)
    duration = int(rules.min_stop_ns)
    still = [stationary(e, profile, rules) for e in event]
    if gap > limit or stamps[-1] - stamps[0] < duration or None in still:
        return Motion(role=role, state="incomplete", max_gap_ns=str(gap), evidence_ids=ids)
    if not any(still):
        return Motion(role=role, state="moving", max_gap_ns=str(gap), evidence_ids=ids)
    first = still.index(True)
    span = stamps[-1] - stamps[first]
    # A preceding motion sample is required even for a transition at the left edge.
    history = [e for e in rows if e.phase == "history"]
    previous = event[first - 1] if first else (history[-1] if history else None)
    if previous is not None and first == 0:
        ids = (previous.evidence_id, *ids)
    if (
        not all(still[first:])
        or span < duration
        or previous is None
        or stationary(previous, profile, rules) is not False
        or not 0 < stamps[first] - int(previous.sample.log_ns) <= limit
    ):
        return Motion(role=role, state="ambiguous", max_gap_ns=str(gap), evidence_ids=ids)
    return Motion(
        role=role,
        state="stopped",
        onset_ns=str(stamps[first]),
        sustained_ns=str(span),
        max_gap_ns=str(gap),
        evidence_ids=ids,
    )


def trace_velocity_chain(report: Preflight, rules: Rules) -> tuple[Motion, ...]:
    stages = report.deployment.control_chain if report.deployment else DEFAULT_CHAIN
    if stages != DEFAULT_CHAIN and rules.version != "d01/1.2":
        raise ValueError("Non-default control chains require D01 1.2")
    return tuple(
        _trace(role, [e for e in report.evidence if e.role == role], report, rules)
        for role in stages
    )


def response_aligned(chain: tuple[Motion, ...], rules: Rules) -> bool:
    onset = [int(m.onset_ns) for m in chain if m.onset_ns is not None]
    return all(
        -int(rules.alignment_ns) <= b - a <= int(rules.max_response_ns) for a, b in pairwise(onset)
    )


def localize(chain: tuple[Motion, ...], rules: Rules) -> Boundary | None:
    """Only name an edge if the full measured prefix and downstream response agree."""
    if not response_aligned(chain, rules):
        return None
    for index, (left, right) in enumerate(pairwise(chain)):
        if left.state != "moving":
            return None
        if all(stage.state == "stopped" for stage in chain[index + 1 :]):
            return EDGES.get((left.role, right.role))
    return None


def interruption(report: Preflight, chain: tuple[Motion, ...], rules: Rules) -> Boundary | None:
    """Locate a recorded tail gap only when the adjacent stream outlives it and stops."""
    if (
        rules.version == "d01/1.0"
        or not report.clock.comparable
        or not response_aligned(chain, rules)
    ):
        return None
    # Require a downstream command to outlive the interruption. Odometry alone is insufficient.
    index = next((i for i, m in enumerate(chain) if m.state == "incomplete"), None)
    if (
        index is None
        or index >= len(chain) - 2
        or any(m.state != "moving" for m in chain[:index])
        or any(m.state != "stopped" for m in chain[index + 1 :])
    ):
        return None
    left, right = chain[index], chain[index + 1]
    profile = report.deployment.motion if report.deployment else None
    samples = [e for e in report.evidence if e.phase == "event" and e.role == left.role]
    if len(samples) < 3 or any(stationary(e, profile, rules) is not False for e in samples):
        return None
    times = [int(s.sample.log_ns) for s in samples]
    last = times[-1]
    limit = int(rules.max_gap_ns)
    onset = right.onset_ns
    if (
        times[0] - int(report.window.start_ns) > limit
        or last - times[0] < int(rules.min_stop_ns)
        or any(not 0 < b - a <= limit for a, b in pairwise(times))
        or int(report.window.end_ns) - last <= limit
        or onset is None
        or not limit < int(onset) - last <= int(rules.max_response_ns)
        or not any(
            e.phase == "event" and e.role == right.role and last < int(e.sample.log_ns) < int(onset)
            for e in report.evidence
        )
    ):
        return None
    return EDGES.get((left.role, right.role))

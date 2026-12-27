"""Resolve action status snapshots by UUID. A retained terminal status is not a new event."""

from nav2_triage.domain.evidence import Preflight
from nav2_triage.domain.incident import Role
from nav2_triage.domain.verdict import Navigation, Rules


def inspect_navigation(report: Preflight, anchor: int | None, rules: Rules) -> Navigation:
    if not report.clock.comparable or anchor is None:
        return Navigation(
            state="blocked",
            evidence_ids=tuple(
                e.evidence_id
                for e in report.evidence
                if e.role == Role.NAVIGATION and e.phase == "event"
            ),
        )
    tolerance = int(rules.alignment_ns)
    rows = [
        e
        for e in report.evidence
        if e.role == Role.NAVIGATION
        and anchor - int(rules.max_goal_age_ns) <= int(e.sample.log_ns) <= anchor + tolerance
    ]
    if not rows:
        return Navigation(state="unknown")
    ids = tuple(e.evidence_id for e in rows)
    selected = report.deployment.goal_id if report.deployment else None
    active = {g.goal_id for e in rows for g in e.sample.goals or () if g.status in (1, 2, 3)}
    if len(active) > 1 or (selected and active and selected not in active):
        return Navigation(state="ambiguous", evidence_ids=ids)
    if not selected:
        selected = next(iter(active), None)
    if selected is None:
        return Navigation(state="unknown", evidence_ids=ids)
    states: list[tuple[int, int]] = []
    for row in rows:
        matches = [g.status for g in row.sample.goals or () if g.goal_id == selected]
        if len(matches) != 1:
            return Navigation(state="ambiguous", evidence_ids=ids)
        t = int(row.sample.log_ns)
        if states and states[-1][1] != matches[0] and (states[-1][1] >= 4 or t == states[-1][0]):
            return Navigation(state="ambiguous", evidence_ids=ids)
        states.append((t, matches[0]))
    last = states[-1][1]
    if last == 2 and any(t <= anchor and s == 2 for t, s in states):
        return Navigation(state="executing", goal_id=selected, evidence_ids=ids)
    if last in (4, 5, 6):
        transition = next(t for t, s in states if s == last)
        if abs(transition - anchor) <= tolerance and any(
            t < transition and s == 2 for t, s in states
        ):
            if last == 6:
                return Navigation(state="aborted", goal_id=selected, evidence_ids=ids)
            return Navigation(
                state="succeeded" if last == 4 else "canceled", goal_id=selected, evidence_ids=ids
            )
    return Navigation(state="unknown", goal_id=selected, evidence_ids=ids)

"""Review observed changes only. No interpolation across gaps or initial quiet periods."""

from bisect import bisect_left, bisect_right
from itertools import pairwise
from math import hypot

from nav2_triage.domain.motion_review import Outcome, Point, SampleRef, Transition
from nav2_triage.domain.verdict import Rules


def _quiet(point: Point, rules: Rules) -> bool:
    v = point.velocity
    return (
        hypot(v.linear_x_m_s, v.linear_y_m_s) <= rules.zero_linear_m_s
        and abs(v.angular_z_rad_s) <= rules.zero_angular_rad_s
    )


def _feedback(
    first: Point, end: int, odometry: tuple[Point, ...], times: list[int], rules: Rules
) -> tuple[Outcome, tuple[int, int] | None, tuple[SampleRef, SampleRef] | None]:
    gap, hold = int(rules.max_gap_ns), int(rules.min_stop_ns)
    slack, deadline = int(rules.alignment_ns), int(rules.max_response_ns)
    rows = None
    bracket = None
    lo = bisect_left(times, first.ns - slack)
    hi = bisect_right(times, end)
    subset = odometry[max(0, lo - 1) : hi]
    if subset:
        rows = (subset[0].row, subset[-1].row)
    if (
        lo == 0
        or (lo >= 2 and times[lo - 2] == times[lo - 1])
        or hi <= lo
        or first.ns - slack - subset[0].ns > gap
        or end - subset[-1].ns > gap
        or any(not 0 < b.ns - a.ns <= gap for a, b in pairwise(subset))
    ):
        outcome = "feedback_gap"
    else:
        quiet = [_quiet(p, rules) for p in subset]
        if all(quiet):
            outcome = "already_quiet" if subset[-1].ns - first.ns >= hold else "insufficient_tail"
        elif not any(quiet):
            outcome = (
                "still_moving" if subset[-1].ns >= first.ns + deadline else "insufficient_tail"
            )
        else:
            k = quiet.index(True)
            if not k or not all(quiet[k:]):
                outcome = "mixed_feedback"
            elif subset[-1].ns - subset[k].ns < hold:
                outcome = "insufficient_tail"
            else:
                before, after = subset[k - 1], subset[k]
                bracket = (
                    SampleRef(
                        row=before.row,
                        delta_ns=before.ns - first.ns,
                        velocity=before.velocity,
                    ),
                    SampleRef(row=after.row, delta_ns=after.ns - first.ns, velocity=after.velocity),
                )
                if after.ns <= first.ns + deadline:
                    outcome = "both_transition"
                elif before.ns >= first.ns + deadline:
                    outcome = "after_reference"
                else:
                    outcome = "straddles_reference"
    return outcome, rows, bracket


def transitions(
    commands: tuple[Point, ...], odometry: tuple[Point, ...], rules: Rules
) -> tuple[Transition, ...]:
    """Each candidate owns its quiet run. A later command cannot confirm an earlier transition."""
    times = [p.ns for p in odometry]
    command_times = [p.ns for p in commands]
    gap, hold = int(rules.max_gap_ns), int(rules.min_stop_ns)
    deadline = int(rules.max_response_ns)
    result: list[Transition] = []
    i = 1
    while i < len(commands):
        previous, first = commands[i - 1], commands[i]
        if _quiet(previous, rules) or not _quiet(first, rules):
            i += 1
            continue
        j = i + 1
        while j < len(commands) and _quiet(commands[j], rules):
            j += 1
        last = commands[j - 1]
        span = last.ns - first.ns
        bracket = None
        rows = None
        end = min(last.ns, first.ns + deadline + hold + gap)
        # A recording dropout long after the review window cannot invalidate the onset.
        stop = bisect_left(command_times, end, i, j)
        # Never infer a command through a subsequent motion request or a recording cut.
        # Check both cuts too: ID order cannot choose a winner at a tied recording time.
        if (
            (i >= 2 and commands[i - 2].ns == previous.ns)
            or (stop + 1 < len(commands) and commands[stop + 1].ns == commands[stop].ns)
            or any(not 0 < b.ns - a.ns <= gap for a, b in pairwise(commands[i - 1 : stop + 1]))
        ):
            outcome = "command_gap"
        elif span < hold:
            if j == len(commands):
                outcome = "insufficient_tail"
            elif not 0 < commands[j].ns - last.ns <= gap:
                outcome = "command_gap"
            elif commands[j].ns - first.ns > hold:
                outcome = "insufficient_tail"
            else:
                outcome = "brief_zero"
        else:
            outcome, rows, bracket = _feedback(first, end, odometry, times, rules)
        result.append(
            Transition(
                command_ns=str(first.ns),
                command_rows=(previous.row, first.row, last.row),
                command_span_ns=str(span),
                feedback_rows=rows,
                feedback_bracket=bracket,
                outcome=outcome,
            )
        )
        i = j
    return tuple(result)

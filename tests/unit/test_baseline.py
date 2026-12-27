"""Counterfactuals on normalized signals. No side effects or live robot commands."""

from pathlib import Path

import pytest

from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.preflight import preflight
from nav2_triage.diagnostics.baseline import diagnose
from nav2_triage.domain.evidence import Goal, Monitor, Velocity

FOLDER = Path(__file__).resolve().parents[2] / "examples" / "incidents"


@pytest.fixture(scope="module")
def original():
    return preflight(FOLDER / "protection.json", McapReader())


def alter(report, role, transform):
    rows = []
    for row in report.evidence:
        if row.role == role:
            change = transform(row.sample)
            if change is None:
                continue
            row = row.model_copy(update={"sample": row.sample.model_copy(update=change)})
        rows.append(row)
    return report.model_copy(update={"evidence": tuple(rows)})


def velocity(x=0.0, y=0.0, w=0.0):
    return Velocity(linear_x_m_s=x, linear_y_m_s=y, angular_z_rad_s=w)


def end_goal(report, status, at="2000000000"):
    prior = next(e for e in report.evidence if e.role == "navigation")
    goal = prior.sample.goals[0].model_copy(update={"status": status})
    event = prior.model_copy(
        update={
            "evidence_id": "e" * 64,
            "sample": prior.sample.model_copy(update={"goals": (goal,), "log_ns": at}),
        }
    )
    return report.model_copy(update={"evidence": (*report.evidence, event)})


@pytest.mark.parametrize(
    ("status", "verdict"), [(4, "expected_stop"), (5, "expected_stop"), (6, "inconclusive")]
)
def test_goal_transition_near_stop(original, status, verdict):
    report = alter(original, "monitor", lambda _: None)
    for role in ("upstream", "smoothed"):
        report = alter(
            report,
            role,
            lambda s: {"velocity": velocity()} if int(s.log_ns) >= 2_000_000_000 else {},
        )
    diagnosis = diagnose(end_goal(report, status))
    assert diagnosis.decision.verdict == verdict
    if status == 6:
        assert diagnosis.navigation.state == "aborted"


def test_terminal_goal_and_monitor_conflict(original):
    assert diagnose(end_goal(original, 4)).decision.reason == "conflicting_stop_signals"


def test_terminal_goal_with_ongoing_upstream_motion_is_uncertain(original):
    report = alter(original, "monitor", lambda _: None)
    assert diagnose(end_goal(report, 5)).decision.verdict == "inconclusive"


def test_old_goal_not_a_new_cancellation(original):
    report = alter(
        original, "navigation", lambda s: {"goals": (s.goals[0].model_copy(update={"status": 5}),)}
    )
    result = diagnose(report)
    assert result.navigation.state == "unknown" and result.decision.verdict == "inconclusive"


def test_multiple_active_goals_are_ambiguous(original):
    report = alter(
        original, "navigation", lambda s: {"goals": (*s.goals, Goal(goal_id="3" * 32, status=2))}
    )
    assert diagnose(report).navigation.state == "ambiguous"
    assert diagnose(report).decision.verdict == "inconclusive"


@pytest.mark.parametrize(
    "v", [velocity(w=0.4), velocity(y=0.3), velocity(0.01, 0.01), velocity(w=0.02001)]
)
def test_rotation_and_planar_motion_are_not_stationary(original, v):
    report = alter(original, "odometry", lambda _: {"velocity": v})
    assert diagnose(report).decision.verdict == "no_stop_observed"


def test_threshold_inclusive_and_minimum_duration(original):
    report = alter(
        original,
        "odometry",
        lambda s: (
            {"velocity": velocity(0.01, w=0.02)}
            if int(s.log_ns) >= 2_200_000_000
            else {"velocity": velocity(0.4)}
        ),
    )
    assert diagnose(report).velocity_chain[-1].sustained_ns == "200000000"


@pytest.mark.parametrize("fault", ["gap", "unknown", "started_still", "short", "resumed"])
def test_coverage_guards_against_false_stop(original, fault):
    def transform(sample):
        if fault == "gap" and sample.log_ns == "2200000000":
            return None
        if fault == "unknown" and sample.log_ns == "2100000000":
            return {"velocity": None}
        if fault == "started_still":
            return {"velocity": velocity()}
        if fault == "short" and int(sample.log_ns) < 2_300_000_000:
            return {"velocity": velocity(0.4)}
        if fault == "resumed" and sample.log_ns == "2400000000":
            return {"velocity": velocity(0.4)}
        return {}

    assert diagnose(alter(original, "odometry", transform)).decision.verdict == "inconclusive"


@pytest.mark.parametrize(
    ("role", "edge"), [("output", "output_to_odometry"), ("smoothed", "upstream_to_smoothed")]
)
def test_first_measured_divergence(original, role, edge):
    report = alter(original, "monitor", lambda _: None)
    report = alter(
        report,
        role,
        lambda s: (
            {"velocity": velocity(0.4 if role == "output" else 0.0)}
            if int(s.log_ns) >= 2_000_000_000
            else {}
        ),
    )
    result = diagnose(report)
    assert result.decision.verdict == "boundary_localized"
    assert result.decision.boundary == edge


def test_stale_header_alone_does_not_override_polygon(original):
    report = alter(
        original, "observation", lambda s: {"header_ns": str(int(s.log_ns) - 700_000_000)}
    )
    assert diagnose(report).decision.reason == "polygon_and_scan_conflict"


def test_invalid_source_with_fresh_scan_does_not_diagnose_lidar(original):
    report = alter(
        original,
        "monitor",
        lambda _: {"monitor": Monitor(action_type=1, polygon_name="invalid source")},
    )
    result = diagnose(report)
    assert result.decision.reason == "invalid_source_unresolved"
    assert result.observation.state == "fresh"


def test_scan_recording_gap_blocks_mechanism_claim():
    report = preflight(FOLDER / "stale.json", McapReader())
    report = alter(report, "observation", lambda s: None if s.log_ns == "1680000000" else {})
    result = diagnose(report)
    assert result.observation.issue == "scan_recording_gap"
    assert result.decision.verdict == "boundary_localized"

"""Fixed host gates must reject misleading evidence even on action success."""

import pytest
from pydantic import ValidationError

from nav2_triage.adapters.experiments.navigation_sources import origin, runner_digest
from nav2_triage.application.experiments.navigation import MissionPlan, Trace, assess


def mission():
    trace = Trace(
        events=[
            (100, "goal"),
            (200, "normal"),
            (1400, "freeze"),
            (3100, "restore"),
            (4600, "blackout"),
            (6400, "resume"),
            (10000, "result:4"),
            (10800, "end"),
        ],
        paths=[(150, (2.0, 0.0))],
        states=[
            (1850, 1, "invalid source"),
            (3150, 0, ""),
            (5000, 1, "invalid source"),
            (6450, 0, ""),
        ],
    )
    x = 0.0
    for t in range(200, 10801, 50):
        if t % 100 == 0:
            payload = str(t).encode()
            trace.raw.append((t, t, payload))
            if not 4600 <= t < 6400:
                trace.scan.append((t, 1400 if 1400 <= t < 3100 else t, payload))
        v = 0.0 if 1850 <= t < 3150 or 5000 <= t < 6450 or t >= 10000 else 2.0 / 7.05
        trace.upstream.append((t, 0.3, 0.3))
        trace.output.append((t, v, v))
        x += v * 0.05
        trace.truth.append((t, (x, 0.0)))
        trace.odom.append((t, (x, 0.0)))
    return trace


def review(trace):
    digest = "1" * 64
    return assess(
        MissionPlan(),
        trace,
        plan_sha256=digest,
        environment_sha256=digest,
        params_sha256=digest,
        recording_sha256=digest,
    )


def test_demand_and_motion_are_independent():
    trace = mission()
    assert review(trace).status == "passed"
    trace.truth[50] = (2700, (1.1, 0.0))
    trace.upstream = [row for row in trace.upstream if not 4600 <= row[0] < 6400]
    trace.output[105] = (5450, 0.0, 0.05)
    result = review(trace)
    assert result.status == "regression"
    assert "truth_motion" in result.segments[1].issues
    assert set(result.segments[3].issues) == {"no_demand", "unsafe_output"}


def test_relay_and_state_are_observed():
    trace = mission()
    trace.scan = trace.raw.copy()
    trace.states = []
    result = review(trace)
    for i in (1, 3):
        assert {"relay", "stop_event"} <= set(result.segments[i].issues)


def test_truncated_recording_and_forged_schedule():
    trace = mission()
    trace.events.pop()
    with pytest.raises(ValueError, match="Incomplete"):
        review(trace)
    trace = mission()
    trace.events[3] = (3400, "restore")
    with pytest.raises(ValueError, match="duration"):
        review(trace)


@pytest.mark.parametrize(
    "value",
    [{"freeze_ms": 1399}, {"blackout_ms": 2401}, {"command": "echo"}, {"freeze_ms": "1700"}],
)
def test_only_bounded_data(value):
    with pytest.raises(ValidationError):
        MissionPlan.model_validate(value)


def test_source_locations_follow_only_approved_snapshot():
    files = {
        "navigation_bench/stack.py": b"monitor.update(source_timeout=0.5)",
        "navigation_bench/worker.py": b"\nGetParameters.Request(names=['source_timeout'])",
    }
    params = b"collision_monitor:\n  ros__parameters:\n    source_timeout: 0.5"
    digest = runner_digest(files)
    ref = origin(files, digest, params, 0.5, 0.5)
    assert (ref.generator_line, ref.reader_line, ref.config_line) == (1, 2, 3)
    files["navigation_bench/worker.py"] += b"\n"
    changed = origin(files, digest, params, 0.5, 0.5)
    assert changed.generator_line is None and changed.reader_line is None
    assert changed.current_sha256 != digest and changed.effective_s == 0.5

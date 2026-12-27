"""EA-001: offline observer isolation, timing, and retention integration."""

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from edge import collector_guard as guard
from edge.timing import MS, TimingWatch
from edge.window import validate_window
from evals.edge_timing import Alert, Label, replay, score
from nav2_triage.application.collector_quality import review_capture
from nav2_triage.domain.quality import CollectorQuality
from nav2_triage.domain.retention import WindowConfig
from scripts.replay_collector import ROOT, SITE
from scripts.replay_collector import replay as capture
from scripts.replay_field import demonstrate


def test_idle_before_first_frame_and_recovery_do_not_invent_repeats():
    watch = TimingWatch(400, 400)
    assert watch.poll(500 * MS) is None
    assert watch.receive(500 * MS, 7) is None
    assert watch.poll(899 * MS) is None
    assert watch.poll(900 * MS) == "arrival_gap"
    assert watch.poll(1100 * MS) is None
    assert watch.receive(1100 * MS, 7) is None
    assert watch.poll(1400 * MS) is None
    assert watch.receive(1400 * MS, 7) is None
    assert watch.receive(1500 * MS, 7) == "header_repeated"
    assert watch.receive(1600 * MS, 7) is None
    with pytest.raises(ValueError, match="non_monotonic"):
        watch.poll(1200 * MS)


def test_observer_and_independent_scoring_are_separate():
    frames = [(100, 1), (200, 2), (300, 3), (400, 4)]
    alerts = replay(frames, 0, 1000, repeat_ms=400, silence_ms=400)
    assert alerts == [Alert("arrival_gap", 800)]
    assert not replay(frames, 0, 1000, repeat_ms=400, silence_ms=None)
    result = score(
        [Label("arrival_gap", 500, 1000, 900)], alerts * 2, 0, 1000, pre_ms=400, post_ms=100
    )
    assert result.events[0].delay_ms == 300
    assert result.events[0].response_in_window is False
    assert result.false_alarms == tuple(alerts)
    wrong = score([Label("header_repeated", 500, 1000)], alerts, 0, 1000, pre_ms=400, post_ms=200)
    assert not wrong.events[0].alert and wrong.false_alarms == tuple(alerts)


def test_first_window_uses_first_alarm_even_when_false_and_excludes_right_edge():
    labels = [Label("header_repeated", 300, 500, 400), Label("arrival_gap", 600, 900, 700)]
    alarms = [Alert("arrival_gap", 100), Alert("header_repeated", 350), Alert("arrival_gap", 650)]
    measured = score(labels, alarms, 0, 1000, pre_ms=100, post_ms=600)
    assert measured.first_trigger == alarms[0] == measured.false_alarms[0]
    assert all(e.onset_and_response for e in measured.events)
    assert [e.in_first_window for e in measured.events] == [True, False]
    empty = score(labels, [], 0, 1000, pre_ms=100, post_ms=600)
    assert empty.first_trigger is None and not any(e.in_first_window for e in empty.events)


def test_silence_threshold_schema_allows_omission_but_not_null():
    schema = guard.read(ROOT / "contracts/v1/collector-window.schema.json")
    validator = Draft202012Validator(schema)
    old = guard.read(SITE / "window.json")
    validator.validate(old)
    validator.validate(guard.read(SITE / "window-gap.json"))
    assert not validator.is_valid({**old, "silence_ms": None})


@pytest.mark.parametrize("bad", [True, None, -1, 501])
def test_guard_and_workstation_reject_invalid_thresholds(bad):
    config = dict(guard.read(SITE / "window-gap.json"), silence_ms=bad)
    task = {
        "duration_s": 45,
        "max_bytes": 134217728,
        "follow_up": None,
        "channels": [{"role": "observation", "message_type": "sensor_msgs/msg/LaserScan"}],
    }
    with pytest.raises(guard.Denied):
        validate_window(config, task)
    with pytest.raises(ValidationError):
        WindowConfig.model_validate_json(json.dumps(config))


def test_gap_capture_is_readable_and_rejects_inconsistent_arrivals(tmp_path: Path):
    folder = tmp_path / "recording"
    info = capture(folder, gap=True)
    assert info["readback"] == "verified" and info["synthetic_withheld"] == 5
    review = review_capture(folder)
    assert "arrival_gap:/demo/scan" in review.findings
    w = review.quality.window
    assert w.trigger == "arrival_gap"
    assert w.last_arrival_ns == 500 * MS and w.trigger_elapsed_ns == 900 * MS
    assert not w.pre_truncated
    raw = review.quality.model_dump(mode="json")
    raw["window"]["last_arrival_ns"] += 1
    with pytest.raises(ValidationError, match="Silence trigger"):
        CollectorQuality.model_validate_json(json.dumps(raw))


def test_gap_enters_workbench_without_attributing_sensor_failure(tmp_path):
    result = demonstrate(tmp_path / "case", gap=True)
    assert "arrival_gap:/demo/scan" in result.capture.findings
    assert result.diagnosis.decision.reason == "invalid_source_unresolved"
    assert result.field_check.comparison == "agrees"

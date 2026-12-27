"""D4: real CDR and MCAP, deterministic clock, no live transport."""

import ast
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator
from mcap.reader import make_reader

from edge import collector_guard as guard
from edge import window
from edge.recording import Session
from nav2_triage.application.collector import prepare_task
from nav2_triage.application.collector_quality import review_capture
from nav2_triage.application.inspect import load_document
from nav2_triage.domain.collector import CollectorStatus
from scripts.replay_collector import ROOT, SITE, SOURCE, Replay, replay


def make_session(folder, **options):
    path = folder / "task.json"
    receipt = prepare_task(
        SITE / "request.json", SITE / "target.json", SITE / "policy.json", None, path
    )
    task = guard.read(path)
    config = {**guard.read(SITE / "window.json"), **options}
    backend = Replay(folder, task)
    return Session(
        folder, task, receipt, "offline_replay", clock=lambda: backend.now, window=config
    ), backend


def rows(path):
    with path.open("rb") as stream:
        return [
            (c.topic, s.name, m.log_time, m.publish_time, m.sequence, m.data)
            for s, c, m in make_reader(stream, validate_crcs=True).iter_messages()
        ]


def test_window_rewrites_only_selected_interval_without_changing_message_metadata(tmp_path):
    folder = tmp_path / "incident"
    assert replay(folder, window=True)["stored"] == 46
    check = review_capture(folder)
    w = check.quality.window
    assert w.trigger == "header_repeated" and w.trigger_elapsed_ns == 900_000_000
    assert (w.start_elapsed_ns, w.end_elapsed_ns) == (400_000_000, 1300_000_000)
    assert w.expired == 20 and w.evicted == w.unwritten == 0
    source = rows(SOURCE.with_suffix(".mcap"))
    topics = {c.topic for c in check.quality.channels}
    expected = [
        r
        for r in source
        if r[0] in topics and w.start_elapsed_ns <= r[2] - source[0][2] < w.end_elapsed_ns
    ]
    assert rows(folder / "bag/replay.mcap") == expected
    assert check.findings == ("header_repeated:/demo/scan",)
    schema = guard.read(ROOT / "contracts/v1/collector-window.schema.json")
    Draft202012Validator(schema).validate(guard.read(SITE / "window.json"))
    ast.parse((ROOT / "edge/window.py").read_text("utf-8"), feature_version=(3, 10))


def test_manual_marker_detected_without_messages_and_deadline_is_exclusive(tmp_path):
    session, backend = make_session(tmp_path, repeat_role=None, repeat_ms=None)
    session.started = session.last_update = 0
    session.transition("recording")
    topic = session.task["channels"][0]["topic"]
    writes = []

    def write(_, data, stamp):
        writes.append((data, stamp))

    for ms in (499, 500, 800):
        backend.now = ms * window.MS
        session.accept(topic, b"old", 1000 - ms, write)
    assert not writes
    (tmp_path / "trigger").touch()
    backend.now = 1000 * window.MS
    assert session.active()
    assert (
        load_document(tmp_path / "status.json", CollectorStatus).window_progress.phase
        == "triggered"
    )
    for ms in (1100, 1399, 1400):
        backend.now = ms * window.MS
        session.accept(topic, b"new", ms, write)
    assert writes == [(b"old", 500), (b"old", 200), (b"new", 1100), (b"new", 1399)]
    assert session.stop_reason == "window_end"
    assert session.window.trigger == "operator" and session.window.at == 1000 * window.MS
    assert session.quality.log_regressions == 1


@pytest.mark.parametrize(
    ("options", "reason"),
    [
        ({"repeat_role": None, "repeat_ms": None}, "window_not_triggered"),
        ({"max_messages": 3}, "pre_window_truncated"),
        ({"buffer_bytes": 1600}, "pre_window_truncated"),
        ({"buffer_bytes": 1}, "frame_exceeds_buffer"),
        ({"post_ms": 900}, "post_window_truncated"),
        ({"pre_ms": 1100}, "pre_window_truncated"),
    ],
)
def test_incomplete_retention_cannot_pass(tmp_path, options, reason):
    session, backend = make_session(tmp_path, **options)
    status = session.run(backend)
    assert status["state"] == "partial" and status["reason"] == reason
    review = review_capture(tmp_path)
    assert reason in review.findings
    w = review.quality.window
    assert w.peak_buffer_bytes <= w.config.buffer_bytes
    if w.trigger is None:
        assert not (tmp_path / "bag").exists()
        assert status["artifact"] is None and w.unwritten > 0
    else:
        assert status["artifact"] is not None
    if "max_messages" in options or options.get("buffer_bytes") == 1600:
        assert w.evicted > 0


@pytest.mark.parametrize("initial", [True, False])
def test_free_space_floor_blocks_start_or_preserves_partial_artifact(
    tmp_path, monkeypatch, initial
):
    session, backend = make_session(tmp_path)

    def space(_):
        return SimpleNamespace(free=1 if initial or backend.now >= 1100 * window.MS else 10**10)

    monkeypatch.setattr(window.shutil, "disk_usage", space)
    result = session.run(backend)
    assert result["reason"] == "disk_reserve"
    if initial:
        assert result["state"] == "blocked" and not (tmp_path / "bag").exists()
    else:
        assert result["state"] == "partial" and result["artifact"]
        assert "disk_reserve" in review_capture(tmp_path).findings


@pytest.mark.parametrize(
    "options",
    [
        {"max_messages": True},
        {"pre_ms": 45_000},
        {"repeat_role": "output"},
        {"repeat_ms": 501},
        {"reserve_bytes": 0},
        {"buffer_bytes": 2**30},
        {"path": "somewhere"},
    ],
)
def test_window_cannot_expand_the_assignment(tmp_path, options):
    with pytest.raises(guard.Denied):
        make_session(tmp_path, **options)


def test_startup_evidence_must_use_full_capture(tmp_path):
    session, _ = make_session(tmp_path)
    task = {**session.task, "follow_up": {"include_startup": True}}
    with pytest.raises(guard.Denied, match="startup_requires_full_capture"):
        window.validate_window(session.window.config, task)

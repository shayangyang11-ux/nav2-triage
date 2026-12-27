"""Offline interruption, prefix validation and source preservation."""

import hashlib
import json
import struct
from unittest.mock import Mock

import pytest
from jsonschema import Draft202012Validator
from mcap.opcode import Opcode

from edge import collector_guard as guard
from edge.recording import Session
from edge.ros2_recorder import RosRecorder
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.adapters.recording.recovery import recover_mcap
from nav2_triage.application.collector_quality import review_capture
from nav2_triage.application.ports import InputError
from nav2_triage.application.recovery import recover_capture
from nav2_triage.interfaces.cli import execute
from scripts.replay_collector import ROOT, SITE, Replay, replay
from scripts.replay_interruption import demonstrate


def test_crash_only_preserves_flushed_messages(tmp_path):
    folder = tmp_path / "crash"
    assert demonstrate(folder)["verified"] == 36
    report = guard.read(folder / "recovered/recovery.json")
    Draft202012Validator(guard.read(ROOT / "contracts/v1/collector-recovery.schema.json")).validate(
        report
    )
    assert report["data"]["checked_chunk_crcs"] == 1
    assert sum(report["data"]["counts"].values()) == 36
    assert report["state"] == "partial" and report["source_state"] == "recording"
    with pytest.raises(InputError, match="new directory"):
        recover_capture(
            folder / "interrupted", folder / "task.json", folder / "recovered", recover_mcap
        )


@pytest.fixture
def interrupted(tmp_path):
    root = tmp_path / "original"
    replay(root)
    status = guard.read(root / "status.json")
    status.update(state="failed", artifact=None, reason="worker_exit")
    status.pop("quality_sha256")
    (root / "status.json").write_text(json.dumps(status), encoding="utf-8")
    return root, root / "task.json", root / "bag/replay.mcap", tmp_path / "out"


def frame(raw, wanted):
    offset = 8
    while offset < len(raw):
        opcode, length = struct.unpack_from("<BQ", raw, offset)
        if opcode == wanted:
            return offset
        offset += 9 + length
    raise AssertionError(wanted)


@pytest.mark.parametrize("tail", ["full", "summary", "no_end", "partial_record"])
def test_recovery_cli_and_original_immutability(interrupted, tail, capsys):
    folder, task, path, out = interrupted
    raw = path.read_bytes()
    if tail == "summary":
        path.write_bytes(raw[:-50])
    elif tail == "no_end":
        path.write_bytes(raw[: frame(raw, Opcode.DATA_END)])
    elif tail == "partial_record":
        path.write_bytes(raw[: frame(raw, Opcode.MESSAGE_INDEX) + 11])
    original = path.read_bytes()
    assert (
        execute(
            ["collector-recover", str(folder), "--task", str(task), "-o", str(out), "--json"],
            McapReader(),
            recover=recover_mcap,
        )
        == 1
    )
    receipt = json.loads(capsys.readouterr().out)
    result = receipt["data"]
    assert receipt["state"] == "partial" and not (out / "quality.json").exists()
    assert result["source_sha256"] == hashlib.sha256(original).hexdigest()
    assert path.read_bytes() == original
    assert sum(result["counts"].values()) == 76
    assert (result["method"] == "sealed_copy") == (tail == "full")
    assert (out / result["artifact"]["path"]).read_bytes()[
        : result["retained_prefix_bytes"]
    ] == original[: result["retained_prefix_bytes"]]


@pytest.mark.parametrize(
    "problem", ["corrupt_chunk", "empty", "wrong_task", "split", "complete", "oversize"]
)
def test_damaged_and_unrelated_data_are_not_published(interrupted, problem):
    folder, task, path, out = interrupted
    raw = bytearray(path.read_bytes())
    if problem == "corrupt_chunk":
        raw[frame(raw, Opcode.CHUNK) + 80] ^= 1
        path.write_bytes(raw[: frame(raw, Opcode.DATA_END)])
    elif problem == "empty":
        path.write_bytes(raw[: frame(raw, Opcode.CHUNK) + 13])
    elif problem == "wrong_task":
        task.write_text(
            json.dumps({**guard.read(task), "device_id": "different"}), encoding="utf-8"
        )
    elif problem == "split":
        (path.parent / "other.mcap").touch()
    elif problem == "complete":
        (folder / "status.json").write_text(
            json.dumps({**guard.read(folder / "status.json"), "state": "partial"}), encoding="utf-8"
        )
    else:
        struct.pack_into("<Q", raw, frame(raw, Opcode.CHUNK) + 1, 2**32)
        path.write_bytes(raw)
    with pytest.raises(InputError):
        recover_capture(folder, task, out, recover_mcap)
    assert not out.exists()


@pytest.mark.parametrize("manual_only", [True, False])
def test_source_disappears_before_trigger(tmp_path, manual_only):
    source = tmp_path / "source"
    replay(source)
    task = guard.read(source / "task.json")
    receipt = guard.digest(task)
    config = guard.read(SITE / "window.json")
    if manual_only:
        config.update(repeat_role=None, repeat_ms=None)
    folder = tmp_path / "lost"
    folder.mkdir()
    backend = Replay(folder, task)
    session = Session(
        folder, task, receipt, "offline_replay", window=config, clock=lambda: backend.now
    )
    accept = session.accept

    def simulate(*args):
        if backend.now >= 700_000_000:
            session.disconnect("no_publisher:observation")
        else:
            accept(*args)

    session.accept = simulate
    status = session.run(backend)
    assert status["state"] == "partial"
    review = review_capture(folder, source / "task.json")
    assert "publisher_missing" in review.findings
    if manual_only:
        assert not status["artifact"] and review.quality.window.trigger is None
    else:
        assert status["artifact"] and review.quality.window.trigger == "source_lost"


@pytest.mark.parametrize("writing", [True, False])
def test_transport_exit_does_not_mask_write_failures(writing):
    session = Mock()
    adapter = RosRecorder.__new__(RosRecorder)
    adapter.executor = Mock()
    adapter.executor.spin_once.side_effect = OSError()
    adapter.callback_failed = writing
    if writing:
        with pytest.raises(OSError):
            adapter.pump(session)
    else:
        adapter.pump(session)
        session.disconnect.assert_called_once_with("executor_interrupted")

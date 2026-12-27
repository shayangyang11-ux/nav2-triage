"""D2 runtime checks without live discovery or a ROS installation."""

import ast
import json
import sys
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from jsonschema import Draft202012Validator
from mcap.reader import make_reader

from edge import collector_guard as guard
from edge import record, ros2_recorder
from edge.recording import Session, sealed_file
from nav2_triage.application.collector import compile_task
from nav2_triage.application.inspect import load_document
from nav2_triage.domain.collector import (
    CollectorPolicy,
    CollectorRequest,
    CollectorStatus,
    fingerprint,
)
from nav2_triage.domain.inventory import CaptureTarget
from scripts.replay_collector import SITE, SOURCE, Replay, replay

ROOT = SITE.parents[1]


@pytest.fixture
def assignment():
    policy = load_document(SITE / "policy.json", CollectorPolicy)
    task = compile_task(
        load_document(SITE / "request.json", CollectorRequest),
        load_document(SITE / "target.json", CaptureTarget),
        policy,
    )
    return task.model_dump(mode="json"), policy.model_dump(mode="json"), fingerprint(task)


def rows(path):
    with path.open("rb") as stream:
        return [
            (channel.topic, schema.name, message.log_time, message.publish_time, message.data)
            for schema, channel, message in make_reader(stream, validate_crcs=True).iter_messages()
        ]


def test_replay_writes_exact_cdr_and_preserves_diagnostic_gaps(tmp_path):
    folder = tmp_path / "capture"
    summary = replay(folder)
    assert summary == {
        "mode": "offline_replay",
        "state": "completed",
        "stored": 76,
        "excluded": 2,
        "channels": 6,
        "readback": "verified",
        "preflight": "partial",
    }
    status = load_document(folder / "status.json", CollectorStatus)
    Draft202012Validator(guard.read(ROOT / "contracts/v1/collector-status.schema.json")).validate(
        guard.read(folder / "status.json")
    )
    assert rows(folder / status.artifact.path) == [
        r for r in rows(SOURCE.with_suffix(".mcap")) if r[0] in status.counts
    ]
    with pytest.raises(FileExistsError):
        replay(folder)
    assert json.loads((folder / "preflight.json").read_bytes())["status"] == "partial"


@pytest.mark.parametrize(
    "reason",
    [
        "operator_stop",
        "payload_limit",
        "duration_limit",
        "unexpected_topic",
        "no_messages",
        "write_failure",
    ],
)
def test_stop_boundaries_do_not_write_late_or_unexpected_data(tmp_path, assignment, reason):
    task, _, receipt = assignment
    topic = task["channels"][0]["topic"]
    now = 0
    stop = False
    write = Mock()
    session = Session(tmp_path, task, receipt, "ros2", clock=lambda: now, cancelled=lambda: stop)

    def pump(active):
        nonlocal now, stop
        if reason in ("duration_limit", "no_messages"):
            now = task["duration_s"] * 10**9
        elif reason == "operator_stop":
            stop = True
        elif reason == "payload_limit":
            task["max_bytes"] = 1
        elif reason == "write_failure":
            write.side_effect = OSError()
        if reason == "no_messages":
            assert not active.active()
        else:
            active.accept(
                "/unapproved" if reason == "unexpected_topic" else topic, b"cdr", 456, write
            )
        assert not active.active()

    result = session.run(nullcontext(SimpleNamespace(pump=pump)))
    assert result["artifact"] is None and sum(result["counts"].values()) == 0
    if reason == "write_failure":
        assert result["state"] == "failed" and result["reason"] == "OSError"
    else:
        write.assert_not_called()
        assert result["reason"] == ("no_messages" if reason == "duration_limit" else reason)
    assert guard.read(tmp_path / "status.json") == result


def test_partial_file_is_preserved_after_stop_and_truncation_is_rejected(tmp_path, assignment):
    task, _, receipt = assignment
    source = Replay(tmp_path, task)
    session = Session(
        tmp_path,
        task,
        receipt,
        "offline_replay",
        clock=lambda: source.now,
        cancelled=lambda: source.now > 300_000_000,
    )
    result = session.run(source)
    assert result["state"] == "partial" and result["reason"] == "operator_stop"
    path = tmp_path / result["artifact"]["path"]
    assert 0 < len(rows(path)) < 76
    with pytest.raises(guard.Denied, match="exceeds_budget"):
        sealed_file(tmp_path, 1)
    with path.open("r+b") as f:
        f.truncate(path.stat().st_size - 1)
    with pytest.raises(guard.Denied, match=r"invalid_mcap_footer|truncated_mcap"):
        sealed_file(tmp_path, task["max_bytes"])


def test_writer_close_must_succeed_before_commit(tmp_path, assignment):
    task, _, receipt = assignment

    class Broken(Replay):
        def __exit__(self, *exc):
            super().__exit__(*exc)
            raise OSError("flush failed")

    source = Broken(tmp_path, task)
    result = Session(tmp_path, task, receipt, "offline_replay", clock=lambda: source.now).run(
        source
    )
    assert result["state"] == "failed" and result["artifact"] is None


@pytest.mark.parametrize("distro", ["humble", "jazzy"])
@pytest.mark.parametrize("rolling", [False, True])
def test_ros_adapter_exact_raw_subscriptions_and_close(
    tmp_path, assignment, monkeypatch, distro, rolling
):
    task, policy, receipt = assignment
    monkeypatch.setenv("ROS_VERSION", "2")
    monkeypatch.setenv("ROS_DISTRO", distro)
    monkeypatch.setenv("ROS_DOMAIN_ID", "25")
    node = Mock()
    node.context.get_domain_id.return_value = 25
    registered = {}

    def subscribe(msg, topic, callback, qos, *, raw):
        assert raw is True
        registered[topic] = (msg, callback)
        return SimpleNamespace(topic_name=topic)

    node.create_subscription.side_effect = subscribe
    writer = Mock()
    ros = Mock()
    ros.create_node.return_value = node
    bag = Mock()
    bag.get_registered_writers.return_value = ["mcap"]
    bag.SequentialWriter.return_value = writer
    bag.TopicMetadata.side_effect = lambda **kw: kw
    for name, mod in {
        "rclpy": ros,
        "rclpy.signals": Mock(),
        "rclpy.executors": Mock(),
        "rosbag2_py": bag,
        "rosidl_runtime_py.utilities": SimpleNamespace(get_message=str),
    }.items():
        monkeypatch.setitem(sys.modules, name, mod)
    graph = {
        c["topic"]: [
            {
                "direction": "publisher",
                "message_type": c["message_type"],
                "node": task["expected_publishers"].get(c["role"], "/sensor"),
                "reliability": "RELIABLE",
                "durability": "VOLATILE",
            }
        ]
        for c in task["channels"]
    }
    monkeypatch.setattr(ros2_recorder.ros2_probe, "discover", lambda _, topics: graph)
    monkeypatch.setattr(ros2_recorder.time, "sleep", lambda _: None)
    now = 0
    config = guard.read(SITE / "window.json") if rolling else None
    session = Session(tmp_path, task, receipt, "ros2", window=config, clock=lambda: now)
    with ros2_recorder.RosRecorder(session, policy):
        session.started = session.last_update = session.clock()
        assert set(registered) == set(graph)
        for topic, (msg, callback) in registered.items():
            assert msg == graph[topic][0]["message_type"]
            callback(b"raw-cdr")
        if rolling:
            writer.open.assert_not_called()
            writer.write.assert_not_called()
            (tmp_path / "trigger").touch()
            now = 100_000_000
            assert session.active()
            writer.open.assert_called_once()
    metadata = [call.args[0] for call in writer.create_topic.call_args_list]
    assert all(("id" in item) == (distro == "jazzy") for item in metadata)
    assert all(item["serialization_format"] == "cdr" for item in metadata)
    assert writer.write.call_count == 6
    writer.close.assert_called_once()
    node.create_publisher.assert_not_called()
    ros.shutdown.assert_called_once()


def test_stalled_worker_is_bounded(tmp_path, assignment, monkeypatch):
    ctx = Mock()
    process = ctx.Process.return_value
    process.exitcode = -9
    process.is_alive.side_effect = [True, True, False]
    stop = ctx.Event.return_value
    stop.is_set.side_effect = [False, True, True, True]
    monkeypatch.setattr(record.multiprocessing, "get_context", lambda _: ctx)
    clock = iter([0, 31, 47])
    monkeypatch.setattr(record.time, "monotonic", lambda: next(clock))
    result = record.supervise(*assignment, tmp_path / "out")
    assert result["state"] == "failed" and result["reason"] == "worker_unresponsive"
    stop.set.assert_called_once()
    process.kill.assert_called_once()


def test_edge_sources_are_portable():
    for name in ("record", "recording", "ros2_recorder", "quality"):
        tree = ast.parse(
            (ROOT / "edge" / (name + ".py")).read_text("utf-8"), feature_version=(3, 10)
        )
        assert all(
            not (node.module or "").startswith("nav2_triage")
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
        )

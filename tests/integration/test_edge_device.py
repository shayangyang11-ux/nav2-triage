"""EA-005: verify device isolation, sensor binding and archive-to-case linkage."""

import json
import struct

import pytest

from edge import collector_guard as guard
from edge.health import sample
from edge.live import MS, Selection, SensorTap, binding
from edge.sensing import Tick
from evals.device_evidence import read_pair
from scripts.compare_edge import REFERENCE
from scripts.edge_station import build, verify
from scripts.replay_collector import SITE
from scripts.replay_field import prepare


def test_namespaced_binding_and_strict_prior_odometry():
    channels = [
        {"role": "odometry", "message_type": "nav_msgs/msg/Odometry", "topic": "/fleet/m1/state"},
        {
            "role": "observation",
            "message_type": "sensor_msgs/msg/LaserScan",
            "topic": "/fleet/m1/lidar",
        },
    ]
    names = binding({"channels": channels})
    assert names == {"odometry": "/fleet/m1/state", "observation": "/fleet/m1/lidar"}
    assert binding({"channels": channels[:1]}) is None
    channels[1]["message_type"] = "sensor_msgs/msg/Image"
    assert binding({"channels": channels}) is None

    class Sink:
        def offer(self, tick):
            seen.append(tick)
            return True

    seen = []
    tap = SensorTap(names, Sink())
    tap.observe("/scan", b"", 1)
    tap.observe(names["odometry"], b"", 1 * MS)
    tap.observe(names["odometry"], b"", 10 * MS)
    tap.observe(names["observation"], struct.pack("<4Bii", 0, 1, 0, 0, 1, 0), 10 * MS)
    tap.poll(109 * MS)
    tap.poll(510 * MS)
    assert seen == [Tick(10, None, 1), Tick(10, 1000, 1), Tick(510, None, 10)]


def test_station_and_tamper_checks(tmp_path):
    folder = tmp_path / "demo"
    result = build(folder)
    pin = result["edge_sha256"]
    assert result["alerts"][0]["kind"] == "arrival_gap"
    assert verify(folder, pin) == result
    path = folder / "edge.json"
    original = guard.read(path)
    for altered in (
        {**original, "recording_sha256": "a" * 64},
        {**original, "status_sha256": "b" * 64},
        {**original, "alerts": [{"kind": "arrival_gap", "at_ms": 999999}]},
        {**original, "failure": "worker_lost"},
    ):
        path.write_text(json.dumps(altered), encoding="utf8")
        with pytest.raises(guard.Denied):
            read_pair(folder / "incident.zip", path, guard.digest(altered))
    path.write_text(json.dumps(original), encoding="utf8")
    with pytest.raises(guard.Denied):
        verify(folder, "f" * 64)
    (folder / "report.html").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Evidence mismatch"):
        verify(folder, pin)


def test_missing_model_keeps_capture_and_case(tmp_path):
    root = tmp_path / "source"
    prepare(root, gap=True, selection=Selection(REFERENCE, "0" * 64))
    capture = root / "capture"
    status = guard.read(capture / "status.json")
    side = guard.read(capture / "edge.json")
    assert status["state"] == "completed"
    assert side["alerts"] is None and side["failure"] == "model_unavailable"
    assert guard.read(capture / "edge-health.json")["capture"] == "completed"
    assert sample(capture)["advisory"] == "degraded"
    result = build(
        tmp_path / "desk",
        capture=capture,
        task=capture / "task.json",
        target=SITE / "target.json",
        pin=guard.digest(side),
    )
    assert result["alerts"] is None and result["recording_sha256"] == status["artifact"]["sha256"]


def test_stale_heartbeat_is_not_active(tmp_path):
    info = {"task_sha256": "f" * 64, "device_id": "station"}
    (tmp_path / "status.json").write_text(json.dumps({**info, "state": "recording"}))
    assert sample(tmp_path)["advisory"] == "unavailable"
    (tmp_path / "edge-health.json").write_text(
        json.dumps(
            {
                **info,
                "schema_version": "edge-health/v1",
                "capture": "recording",
                "heartbeat_monotonic_ns": -4000000000,
            }
        )
    )
    assert sample(tmp_path)["advisory"] == "stale"

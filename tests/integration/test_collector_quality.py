"""D3 capture quality checks without a ROS domain or robot."""

import json
import struct
import sys
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from edge import collector_guard as guard
from edge.quality import ChannelQuality, Subscription, header_ns
from edge.ros2_recorder import loss_options
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.collector_quality import review_capture
from nav2_triage.application.ports import InputError
from nav2_triage.domain.quality import CollectorQuality
from nav2_triage.interfaces.cli import execute
from scripts.replay_collector import ROOT, replay

CHANNEL = {
    "role": "observation",
    "topic": "/robot_a/range",
    "message_type": "sensor_msgs/msg/Range",
}
WRITER = {"direction": "publisher", "reliability": "RELIABLE", "durability": "TRANSIENT_LOCAL"}


def test_stable_arrival_can_hide_repeated_headers(tmp_path, capsys):
    folder = tmp_path / "run"
    replay(folder)
    assert execute(["collector-quality", str(folder), "--json"], McapReader()) == 1
    review = json.loads(capsys.readouterr().out)
    assert review["findings"] == ["header_repeated:/demo/scan"]
    assert review["capture_state"] == "completed" and review["status"] == "review"
    for name, data in [("quality", review["quality"]), ("review", review)]:
        schema = guard.read(ROOT / f"contracts/v1/collector-{name}.schema.json")
        Draft202012Validator(schema).validate(data)
    channels = {c["role"]: c for c in review["quality"]["channels"]}
    scan = channels["observation"]
    assert scan["rate_hz"] == 10 and scan["jitter_ns"] == scan["suspected_gaps"] == 0
    assert scan["header"]["repeats"] == 9
    assert scan["header"]["longest_repeat_ns"] == 900_000_000
    assert (scan["header"]["repeat_first"], scan["header"]["repeat_last"]) == (6, 15)
    assert scan["qos"] is channels["monitor"]["rate_hz"] is channels["output"]["header"] is None


def test_file_binding_verifies_report_assignment_and_mcap(tmp_path):
    folder = tmp_path / "run"
    replay(folder)
    for filename, key, value in [
        ("quality.json", "log_regressions", 1),
        ("task.json", "device_id", "other"),
        ("status.json", "elapsed_ns", 0),
    ]:
        path = folder / filename
        original = path.read_bytes()
        path.write_text(json.dumps({**json.loads(original), key: value}), encoding="utf-8")
        with pytest.raises(InputError, match="disagree"):
            review_capture(folder)
        path.write_bytes(original)
    with (folder / "bag/replay.mcap").open("r+b") as stream:
        stream.seek(17)
        stream.write(b"!")
    with pytest.raises(InputError, match="digest"):
        review_capture(folder)


def test_bounded_gap_heuristic_is_separate_from_loss_and_clock():
    channel = ChannelQuality(CHANNEL)
    channel.subscription = Subscription([WRITER])
    for n, tick in enumerate([0, 10, 20, 30, 40, 50, 100]):
        channel.add(b"\x00\x01\x00\x00" + struct.pack("<iI", 1, n), 200 - n, tick)
    result = channel.report(135)
    assert result["suspected_gaps"] == 1 and result["trailing_silence"]
    assert result["max_interval_ns"] == 50 and result["max_interval_end"] == 7
    assert result["log_regressions"] == 6 and result["qos"]["reported_lost"] is None
    assert result["jitter_ns"] == pytest.approx(14.90712)
    for i in range(101, 300):
        channel.add(b"short", i, i)
    assert len(channel.periods) == 31
    irregular = ChannelQuality({**CHANNEL, "role": "monitor", "message_type": "custom/msg/Event"})
    for i in range(10):
        irregular.add(b"x", i, i)
    assert irregular.report(100)["suspected_gaps"] is None


def test_timestamp_prefix_validity_and_reset():
    assert header_ns(struct.pack(">4xiI", -1, 1)) == -999_999_999
    assert header_ns(b"\x00\x01\x00\x00" + struct.pack("<iI", 1, 10**9)) is None
    assert header_ns(b"\x00\x03" + bytes(12)) is None
    c = ChannelQuality(CHANNEL)
    for i, stamp in enumerate([2, 1, 0, 1, None, 1]):
        data = b"?" if stamp is None else struct.pack(">4xiI", stamp, 1 if stamp else 0)
        c.add(data, i, i)
    h = c.report(6)["header"]
    assert h["repeats"] == 0
    assert h["regressions"] == h["zero"] == h["unreadable"] == 1
    assert int(h["log_minus_header_min_ns"]) < 0


@pytest.mark.parametrize("distro,module", [("humble", "qos_event"), ("jazzy", "event_handler")])
@pytest.mark.parametrize("supported", [True, False])
def test_live_loss_and_qos_observations(monkeypatch, distro, module, supported):
    class Unsupported(Exception):
        pass

    class Callbacks:
        def __init__(self, message_lost):
            self.message_lost = message_lost

        def create_event_handlers(self):
            if not supported and self.message_lost:
                raise Unsupported
            return []

    events = SimpleNamespace(
        SubscriptionEventCallbacks=Callbacks, UnsupportedEventTypeError=Unsupported
    )
    monkeypatch.setitem(sys.modules, "rclpy." + module, events)
    channel = ChannelQuality(CHANNEL)
    qos = channel.subscription = Subscription([WRITER])
    handler = loss_options(distro, qos)["event_callbacks"]
    handler.create_event_handlers()
    if supported:
        assert qos.lost == 0
        for total in [2, 5, 5]:
            handler.message_lost(SimpleNamespace(total_count=total))
        assert qos.lost == 5
    else:
        assert qos.lost is handler.message_lost is None
    qos.refresh([{**WRITER, "reliability": "BEST_EFFORT", "durability": "SYSTEM_DEFAULT"}])
    qos.refresh([WRITER])
    assert qos.changes == 2 and qos.incompatible and qos.unknown
    assert qos.request["reliability"] == "RELIABLE"
    payload = json.dumps(
        {
            "schema_version": "collector-quality/v1",
            "mode": "ros2",
            "task_sha256": "a" * 64,
            "recording_sha256": None,
            "elapsed_ns": 0,
            "log_regressions": 0,
            "channels": [channel.report(0)],
        }
    )
    assert CollectorQuality.model_validate_json(payload).channels[0].qos.changes == 2

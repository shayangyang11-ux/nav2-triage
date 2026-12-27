import json
import struct

import pytest
from mcap.reader import make_reader
from mcap.writer import Writer

from nav2_triage.adapters.recording import samples
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.ports import InputError
from nav2_triage.application.preflight import locate, preflight
from nav2_triage.diagnostics.timebase import elapsed_ns

READER = McapReader()


def check(path):
    return preflight(path, READER)


def test_history_is_separate_and_end_is_exclusive(update):
    result = check(update(history_ns="100000000"))
    assert result.status == "partial"
    assert result.history_start_ns == "1100000000"
    assert [
        (b.role.value, b.history_count, b.event_count) for b in result.bindings if b.channel_id
    ] == [("upstream", 1, 1), ("output", 1, 3)]
    assert [e.phase for e in result.evidence] == ["history"] * 2 + ["event"] * 4
    first, second, *_, last = result.evidence
    assert first.sample.ordinal == 1
    assert elapsed_ns(result, first, second) == 0
    assert elapsed_ns(result, first, last) == 300_000_000
    assert first.sample.velocity.linear_x_m_s == 0.4
    assert last.sample.velocity.linear_x_m_s == 0
    assert last.sample.header_ns is None
    assert last.log_minus_publish_ns is None
    assert last.sample.log_ns == "1400000000"
    upstream, output = result.clock.cadence
    assert upstream.largest_event_gap_ns is None
    assert upstream.last_to_window_end_ns == "300000000"
    assert output.largest_event_gap_ns == output.last_to_window_end_ns == "100000000"


def test_each_reference_round_trips_to_physical_record(case):
    report = check(case)
    for evidence in report.evidence:
        assert locate(case, READER, report.run_id, evidence.evidence_id) == evidence
        with (case.parent / "stop.mcap").open("rb") as f:
            messages = [
                m
                for _, c, m in make_reader(f).iter_messages(log_time_order=False)
                if c.id == evidence.sample.channel_id
            ]
        message = messages[evidence.sample.ordinal]
        assert str(message.log_time) == evidence.sample.log_ns
        assert struct.unpack_from("<d", message.data, 4)[0] == evidence.sample.velocity.linear_x_m_s


@pytest.mark.parametrize(
    "change", ["run", "incident", "window", "mapping", "clock", "recording", "id"]
)
def test_reference_is_bound_to_inputs_and_run(case, update, change):
    first = check(case)
    run = first.run_id
    key = first.evidence[0].evidence_id
    if change == "run":
        other = check(case)
        run = other.run_id
        with pytest.raises(ValueError, match="does not belong"):
            elapsed_ns(first, first.evidence[0], other.evidence[1])
    elif change == "incident":
        update(incident_id="ANOTHER-INCIDENT")
    elif change == "mapping":
        update(topics={"upstream": "/demo/cmd_vel_nav"})
    elif change == "window":
        update(window={"start_ns": "1100000000", "end_ns": "1500000000"})
    elif change == "clock":
        update(clock_domain="system")
    elif change == "recording":
        # Repack the exact same messages with a different MCAP envelope.
        rewrite(case)
    else:
        key = "0" * 64
    with pytest.raises(InputError) as error:
        locate(case, READER, run, key)
    assert error.value.code == "evidence_not_found"


def test_manifest_whitespace_and_object_order_have_no_effect(case):
    report = check(case)
    parsed = json.loads(case.read_text("utf-8"))
    case.write_text(json.dumps(parsed, sort_keys=True), encoding="utf-8")
    assert preflight(case, READER, run_id=report.run_id) == report


def rewrite(
    case, *, namespace="/demo", duplicate=False, extra_channel=False, regress=False, broken=None
):
    path = case.parent / "stop.mcap"
    with path.open("rb") as source:
        original = list(make_reader(source).iter_messages(log_time_order=False))
    with path.open("wb") as stream:
        writer = Writer(stream)
        writer.start(profile="ros2")
        schema = writer.register_schema("geometry_msgs/msg/Twist", "ros2msg", original[0][0].data)
        channels = {
            c: writer.register_channel(namespace + "/" + c, "cdr", schema)
            for c in ("cmd_vel_nav", "cmd_vel")
        }
        if extra_channel:
            writer.register_channel(namespace + "/cmd_vel", "cdr", schema)
        for _, ch, msg in original:
            name = ch.topic.rsplit("/", 1)[1]
            t = msg.log_time
            data = msg.data
            if name == "cmd_vel" and t == 1_400_000_000:
                if regress:
                    t = 1_250_000_000
                if broken is not None:
                    data = broken
            for _ in range(2 if duplicate else 1):
                writer.add_message(channels[name], t, data, msg.publish_time, sequence=msg.sequence)
        writer.finish()


def test_remapped_robot_namespace_keeps_measurements(case, update):
    expected = check(case)
    rewrite(case, namespace="/fleet/robot42")
    actual = check(
        update(
            topics={"upstream": "/fleet/robot42/cmd_vel_nav", "output": "/fleet/robot42/cmd_vel"}
        )
    )
    assert [(e.role, e.sample) for e in expected.evidence] == [
        (e.role, e.sample) for e in actual.evidence
    ]
    assert all(e.topic.startswith("/fleet/robot42/") for e in actual.evidence)


def test_identical_messages_have_unique_retrievable_ordinals(case):
    rewrite(case, duplicate=True)
    result = check(case)
    assert len({e.evidence_id for e in result.evidence}) == 8
    assert [c.duplicate_log_count for c in result.clock.cadence] == [1, 3]
    a, b = result.evidence[:2]
    assert a.sample.log_ns == b.sample.log_ns
    assert a.sample.sequence == b.sample.sequence
    assert a.sample.payload_sha256 == b.sample.payload_sha256
    assert b.sample.ordinal == a.sample.ordinal + 1
    assert locate(case, READER, result.run_id, b.evidence_id) == b


def test_same_name_multiple_channels_is_ambiguous(case):
    rewrite(case, extra_channel=True)
    report = check(case)
    binding = next(b for b in report.bindings if b.role == "output")
    assert binding.status == "ambiguous" and len(binding.candidates) == 2
    assert all(e.role != "output" for e in report.evidence)


@pytest.mark.parametrize(
    ("topics", "reason"),
    [
        ({"output": "/missing"}, "absent:output"),
        ({"odometry": "/demo/cmd_vel"}, "wrong_type:odometry"),
        ({"upstream": "/demo/cmd_vel", "output": "/demo/cmd_vel"}, "shared_topic:output"),
        ({}, "unmapped:output"),
    ],
)
def test_unusable_mappings_do_not_create_observations(update, topics, reason):
    report = check(update(topics=topics))
    assert reason in report.warnings
    assert report.status == "no_data"
    assert not report.evidence and not report.clock.comparable


def test_history_only_and_incomplete_coverage(update):
    report = check(
        update(history_ns="2000000000", window={"start_ns": "1700000000", "end_ns": "1800000000"})
    )
    assert {"empty_event:upstream", "history_clamped", "history_before_recording"} <= set(
        report.warnings
    )
    assert report.status == "no_data" and not report.clock.comparable
    assert len(report.evidence) == 12
    assert all(e.phase == "history" for e in report.evidence)


@pytest.mark.parametrize(
    ("broken", "flag"),
    [
        (b"x", "decode_error"),
        (b"\0\1\0\0" + struct.pack("<6d", float("nan"), 0, 0, 0, 0, 0), "nonfinite_velocity"),
    ],
)
def test_bad_later_message_preserves_locator_without_inventing_zero(case, broken, flag):
    rewrite(case, broken=broken)
    report = check(case)
    last = report.evidence[-1]
    assert last.sample.velocity is None
    assert flag in last.sample.quality_flags
    assert locate(case, READER, report.run_id, last.evidence_id) == last


def test_window_limit_never_silently_truncates(case, monkeypatch):
    monkeypatch.setattr(samples, "MAX_SAMPLES", 3)
    with pytest.raises(InputError) as caught:
        check(case)
    assert caught.value.code == "window_limit"


def test_unsorted_log_cannot_be_repaired_by_sorting(case):
    rewrite(case, regress=True)
    report = check(case)
    assert "log_regression:output" in report.clock.blockers
    assert report.evidence[-1].sample.log_ns == "1250000000"
    with pytest.raises(ValueError, match="blocked"):
        elapsed_ns(report, report.evidence[0], report.evidence[-1])

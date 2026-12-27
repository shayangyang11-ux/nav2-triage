import hashlib

import pytest
from mcap.reader import make_reader
from mcap.writer import CompressionType, IndexType, Writer
from mcap_ros2.decoder import DecoderFactory

from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.inspect import inspect_incident
from nav2_triage.application.ports import InputError


def inspect(case):
    return inspect_incident(case, McapReader())


def test_sample_and_window(case):
    report = inspect(case)
    source = case.parent / "stop.mcap"
    assert report.recording_sha256 == hashlib.sha256(source.read_bytes()).hexdigest()
    assert report.size_bytes == source.stat().st_size
    assert report.has_chunk_index
    assert report.file_stats.message_count == 12
    assert report.window_stats.message_count == 4
    assert report.window_stats.last_ns == "1400000000"
    assert [c.window.message_count for c in report.channels] == [1, 3]
    assert {c.decode_status for c in report.channels} == {"sample_ok"}
    assert "smoothed" in report.missing_roles
    assert "output" not in report.missing_roles
    with source.open("rb") as f:
        reader = make_reader(f, decoder_factories=[DecoderFactory()])
        values = [
            (m.log_time, c.topic, d.linear.x)
            for _, c, m, d in reader.iter_decoded_messages()
            if 1_300_000_000 <= m.log_time < 1_500_000_000
        ]
    assert values == [
        (1_300_000_000, "/demo/cmd_vel", 0.0),
        (1_400_000_000, "/demo/cmd_vel", 0.0),
    ]


def test_window_gap_does_not_remove_channel(update):
    report = inspect(update(window={"start_ns": "1300000000", "end_ns": "1500000000"}))
    upstream, output = report.channels
    assert upstream.window.message_count == 0
    assert upstream.window.first_ns is upstream.window.last_ns is None
    assert "upstream" not in report.missing_roles
    assert output.window.message_count == 2
    assert "empty_window" not in report.warnings


def test_empty_window_does_not_erase_whole_file(update):
    report = inspect(update(window={"start_ns": "0", "end_ns": "1000000000"}))
    assert report.file_stats.message_count == 12
    assert report.window_stats.message_count == 0
    assert report.window_stats.first_ns is report.window_stats.last_ns is None
    assert "empty_window" in report.warnings


@pytest.mark.parametrize("compression", list(CompressionType))
def test_unindexed_out_of_order_and_unknown_encoding(case, update, compression):
    with (case.parent / "other.mcap").open("wb") as f:
        w = Writer(
            f,
            use_statistics=False,
            use_summary_offsets=False,
            use_chunking=compression != CompressionType.NONE,
            compression=compression,
            index_types=IndexType.NONE,
            repeat_channels=False,
            repeat_schemas=False,
        )
        w.start()
        ch = w.register_channel("/vendor", "vendor", 0)
        for t in [2**64 - 1, 0, 8]:
            w.add_message(ch, t, b"opaque", t)
        w.finish()
    report = inspect(update(recording="other.mcap", window={"start_ns": "8", "end_ns": str(2**64)}))
    assert report.file_stats.first_ns == "0"
    assert report.file_stats.last_ns == str(2**64 - 1)
    assert report.window_stats.message_count == 2
    assert not report.has_chunk_index
    assert report.read_mode == "full_scan"
    assert report.channels[0].decode_status == "unsupported"
    assert "undecodable_channels" in report.warnings


def test_empty_channel_and_invalid_cdr(case):
    with (case.parent / "stop.mcap").open("wb") as f:
        w = Writer(f)
        w.start()
        s = w.register_schema("test_msgs/msg/Test", "ros2msg", b"float64 value\n")
        w.register_channel("/unused", "cdr", s)
        ch = w.register_channel("/bad", "cdr", s)
        w.add_message(ch, 1, b"xx", 1)
        w.finish()
    assert [c.decode_status for c in inspect(case).channels] == ["no_sample", "decode_error"]


@pytest.mark.parametrize(
    "damage", ["truncated", "bad_magic", "crc", "empty", "trailing", "summary_crc"]
)
def test_corruption(case, damage):
    file = case.parent / "stop.mcap"
    raw = file.read_bytes()
    corrupt = {
        "empty": b"",
        "truncated": raw[:-3],
        "bad_magic": b"x" + raw[1:],
        "trailing": raw + b"x",
        "crc": raw.replace(b"Vector3", b"Vector2", 1),
        "summary_crc": raw[:-12] + bytes([raw[-12] ^ 1]) + raw[-11:],
    }[damage]
    file.write_bytes(corrupt)
    with pytest.raises(InputError) as caught:
        inspect(case)
    assert caught.value.code == "invalid_mcap"


def test_corrupt_zstd_is_input_error(case):
    file = case.parent / "stop.mcap"
    with file.open("wb") as stream:
        writer = Writer(stream, compression=CompressionType.ZSTD)
        writer.start()
        writer.add_message(writer.register_channel("/demo", "raw", 0), 1, b"hello", 1)
        writer.finish()
    raw = file.read_bytes()
    frame = raw.index(b"\x28\xb5\x2f\xfd")
    file.write_bytes(raw[:frame] + b"x" + raw[frame + 1 :])
    with pytest.raises(InputError) as caught:
        inspect(case)
    assert caught.value.code == "invalid_mcap"

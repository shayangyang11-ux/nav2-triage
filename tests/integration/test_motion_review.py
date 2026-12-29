"""Single-pair review is not an independent label or a verified vehicle response."""

import json
import sqlite3
import struct
from contextlib import closing
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from nav2_triage.adapters.recording.db3 import read_db3
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.motion_review import review_motion
from nav2_triage.application.ports import InputError
from nav2_triage.diagnostics.motion_review import transitions
from nav2_triage.domain.evidence import Velocity
from nav2_triage.domain.motion_review import Point
from nav2_triage.domain.verdict import Rules
from nav2_triage.interfaces.cli import execute

MS = 1_000_000


def point(ms, moving):
    return Point(
        ms,
        ms * MS,
        Velocity(linear_x_m_s=0.0, linear_y_m_s=0.0, angular_z_rad_s=0.3 if moving else 0.0),
    )


def make_bag(path, order="<", stamped=False):
    commands = "geometry_msgs/msg/Twist" + ("Stamped" if stamped else "")
    marker = b"\0\1\0\0" if order == "<" else bytes(4)
    header = struct.pack(order + "III", 3, 23, 4) + b"map\0"
    child = struct.pack(order + "I", 4) + b"bot\0"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
        CREATE TABLE topics(id INTEGER PRIMARY KEY,name TEXT,type TEXT,serialization_format TEXT);
        CREATE TABLE messages(id INTEGER PRIMARY KEY,topic_id INTEGER,timestamp INTEGER,data BLOB);
        INSERT INTO topics VALUES (1,'/wheel','nav_msgs/msg/Odometry','cdr');
        """)
        db.execute("INSERT INTO topics VALUES(2,'/speed',?,'cdr')", (commands,))
        rows = []

        def twist(moving):
            return struct.pack(order + "6d", 0.0, 0.15 if moving else 0.0, 0.0, 0.0, 0.0, 0.0)

        for ms in range(0, 701, 50):
            if ms % 100 == 0:
                rows.append((2, ms * MS, marker + (header if stamped else b"") + twist(ms < 100)))
            rows.append(
                (1, ms * MS, marker + header + child + bytes(344) + twist(ms < 200) + bytes(288))
            )
        db.executemany("INSERT INTO messages(topic_id,timestamp,data) VALUES(?,?,?)", rows)


@pytest.mark.parametrize(("order", "stamped"), [("<", False), (">", True)])
def test_inventory_and_explicit_pair(tmp_path, order, stamped, capsys):
    path = tmp_path / "bag.db3"
    make_bag(path, order, stamped)
    before = path.read_bytes()
    preview = review_motion(path, read_db3)
    assert preview.status == "inventory" and not preview.events
    args = [
        "motion-review",
        str(path),
        "--command-topic",
        "/speed",
        "--odom-topic",
        "/wheel",
        "--json",
    ]
    assert execute(args, McapReader(), motion_reader=read_db3) == 0
    body = json.loads(capsys.readouterr().out)
    schema = Path(__file__).resolve().parents[2] / "contracts/v1/motion-review.schema.json"
    Draft202012Validator(json.loads(schema.read_bytes())).validate(body)
    assert "single_command_topic" in body["limitations"] and "no_root_cause" in body["limitations"]
    stamps = [f for f in body["stamp_findings"] if f["signal"] == "/speed"]
    if stamped:
        assert [(f["kind"], f["count"]) for f in stamps] == [("changed", 1), ("repeated", 6)]
        witness = stamps[0]
        assert witness["before"]["ns"] == witness["after"]["ns"] == "3000000023"
        assert witness["before"]["values"][1] == 0.15 and witness["after"]["values"][1] == 0
        assert [witness[k]["index"] for k in ("before", "after")] == ["1", "4"]
    else:
        assert stamps == []
    (event,) = body["events"]
    assert event["outcome"] == "both_transition"
    assert [x["delta_ns"] for x in event["feedback_bracket"]] == [50 * MS, 100 * MS]
    assert before == path.read_bytes()


@pytest.mark.parametrize(
    ("onset", "expected"),
    [
        (None, "still_moving"),
        (0, "already_quiet"),
        (350, "both_transition"),
        (360, "straddles_reference"),
        (430, "after_reference"),
    ],
)
def test_feedback_brackets_do_not_claim_sub_sample_precision(onset, expected):
    cmd = tuple(point(t, t == 0) for t in range(0, 701, 100))
    odom = tuple(
        point(t, onset is None or t < onset)
        for t in [0, 80, 180, 295, 350 if onset == 350 else 360, 430, 520, 620, 690]
    )
    (event,) = transitions(cmd, odom, Rules())
    assert event.outcome == expected
    if onset == 360:
        assert [r.delta_ns for r in event.feedback_bracket] == [195 * MS, 260 * MS]


def test_initial_idle_and_one_zero_do_not_prove_a_stop():
    cmd = tuple(point(t, t in (200, 400)) for t in range(0, 501, 100))
    events = transitions(cmd, (), Rules())
    assert [e.outcome for e in events] == ["brief_zero", "insufficient_tail"]
    assert all(e.feedback_bracket is None for e in events)


def test_no_interpolation_or_reuse_after_gaps():
    cmd = tuple(point(t, t == 0) for t in [0, 100, 200, 300, 400, 500, 600, 700, 2500])
    odom = tuple(point(t, t < 200) for t in [0, 100, 200, 500, 600, 700])
    assert transitions(cmd, odom, Rules())[0].outcome == "feedback_gap"
    assert transitions(cmd[:2] + cmd[3:], odom, Rules())[0].outcome == "command_gap"


@pytest.mark.parametrize(
    ("mutation", "reason"),
    [
        ("UPDATE messages SET timestamp=1 WHERE id=11", "recording_clock_regression"),
        ("UPDATE messages SET data=X'00010000' WHERE id=1", "invalid_db3"),
        ("UPDATE topics SET name='/speed' WHERE id=1", "invalid_db3"),
        ("UPDATE topics SET serialization_format='other' WHERE id=2", "invalid_motion_pair"),
    ],
)
def test_bad_inputs_fail_closed(tmp_path, mutation, reason):
    path = tmp_path / "bag.db3"
    make_bag(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(mutation)
    with pytest.raises(InputError) as exc:
        review_motion(path, read_db3, "/speed", "/wheel")
    assert exc.value.code == reason


def test_missing_feedback_and_active_bag(tmp_path):
    path = tmp_path / "bag.db3"
    make_bag(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM messages WHERE topic_id=1")
    inv = review_motion(path, read_db3)
    assert inv.status == "missing_tracks" and "missing_odometry" in inv.limitations
    (tmp_path / "bag.db3-wal").touch()
    with pytest.raises(InputError) as exc:
        review_motion(path, read_db3)
    assert exc.value.code == "active_db3"


def test_tied_record_at_window_cut_cannot_confirm_transition():
    cmd = tuple(point(t, t == 0) for t in range(0, 701, 100))
    odom = tuple(point(t, t < 200) for t in range(0, 701, 50))
    assert transitions(cmd, odom, Rules())[0].outcome == "both_transition"
    assert transitions((point(0, False), *cmd), odom, Rules())[0].outcome == "command_gap"
    assert transitions(cmd, (point(0, False), *odom), Rules())[0].outcome == "feedback_gap"


def test_header_regression_does_not_replace_recorder_time(tmp_path):
    path = tmp_path / "stamped.db3"
    make_bag(path, stamped=True)
    with closing(sqlite3.connect(path)) as db, db:
        data = db.execute("SELECT data FROM messages WHERE id=4").fetchone()[0]
        db.execute(
            "UPDATE messages SET data=? WHERE id=4", (data[:4] + struct.pack("<i", 2) + data[8:],)
        )
    result = review_motion(path, read_db3, "/speed", "/wheel")
    (retreat,) = [f for f in result.stamp_findings if f.kind == "regression"]
    assert (retreat.axis, retreat.before.index, retreat.after.index) == ("header", "1", "4")
    assert result.basis == "recorder_time" and result.events[0].command_ns == str(100 * MS)

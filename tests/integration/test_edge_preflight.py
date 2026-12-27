"""Public DB3 observations stay separate from labelled fleet evidence."""

import sqlite3
import struct
from contextlib import closing

import pytest

from evals.edge_rosbag import read_bag
from scripts.edge_preflight import run


def fixture(path, *, reverse=False):
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
        CREATE TABLE topics(id INTEGER PRIMARY KEY,name TEXT,type TEXT,serialization_format TEXT);
        CREATE TABLE messages(id INTEGER PRIMARY KEY,topic_id INTEGER,timestamp INTEGER,data BLOB);
        INSERT INTO topics VALUES
         (1,'/front/laser','sensor_msgs/msg/LaserScan','cdr'),
         (2,'/wheels','nav_msgs/msg/Odometry','cdr'),
         (3,'/fused','nav_msgs/msg/Odometry','cdr');""")
        rows = [
            (1, 0, 0),
            (2, 0, 0),
            (3, 10, 0),
            (2, 200, 200),
            (2, 450, 450),
            (1, 800, 100),
            (1, 850, 600),
            (2, 900, 900),
            (1, 1350, 1100),
            (2, 1450, 1450),
            (1, 1400 if reverse else 1850, None),
            (2, 2400, 2400),
        ]
        for i, (topic, log, stamp) in enumerate(rows, 1):
            data = (
                struct.pack("<Iii", 256, 100 + stamp // 1000, stamp % 1000 * 1000000)
                if stamp is not None
                else b""
            )
            db.execute("INSERT INTO messages VALUES(?,?,?,?)", (i, topic, log * 1000000, data))


def test_ambiguous_topic_clocks_window_and_trace(tmp_path):
    path = tmp_path / "two wheels.db3"
    fixture(path)
    with pytest.raises(ValueError, match="--odom-topic"):
        read_bag(path)
    out = tmp_path / "report"
    result = run(out, bag=path, odom="/wheels")
    assert result["admission_eligible"] is False
    row = result["recordings"][0]
    assert row["source"]["mapping"] == {"scan": "/front/laser", "odom": "/wheels"}
    assert row["classes"] == {"record_only": 1, "header_only": 1, "both": 1, "unknown": 1}
    first = row["intervals"][0]
    assert first["rows"] == [1, 6] and first["odom_between"] == 2
    assert first["odom_max_silence_ms"] == 350 and first["next_outside_window"]
    assert row["outside_window"] == 1 and "open_tail" in row["risks"]
    assert result == run(out, bag=path, odom="/wheels", verify=True)
    (out / "preflight.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="mismatch"):
        run(out, bag=path, odom="/wheels", verify=True)


def test_untrusted_or_unfinished_recording(tmp_path):
    path = tmp_path / "test.db3"
    fixture(path, reverse=True)
    with pytest.raises(ValueError, match="regressing"):
        read_bag(path, odom="/wheels")
    with pytest.raises(ValueError, match="archive digest"):
        run(tmp_path / "out", archive=path)
    with pytest.raises(ValueError, match="digest"):
        read_bag(path, expected="0" * 64)
    (tmp_path / "test.db3-wal").touch()
    with pytest.raises(ValueError, match="finalized"):
        read_bag(path, odom="/wheels")

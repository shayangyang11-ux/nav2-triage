"""Small synthetic ROS 2 DB3 fixture shared by the release gate and integration tests."""

import sqlite3
import struct
from contextlib import closing

MS = 1_000_000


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

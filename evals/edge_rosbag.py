"""Read only the two CDR header tracks of a closed ROS 2 SQLite recording."""

import sqlite3
from contextlib import closing
from hashlib import file_digest
from time import monotonic

from edge import collector_guard as guard
from edge.quality import header_ns
from nav2_triage.diagnostics.sensor_timing import Point

TYPES = {
    "scan": "sensor_msgs/msg/LaserScan",
    "odom": "nav_msgs/msg/Odometry",
    "imu": "sensor_msgs/msg/Imu",
}
MAX_MESSAGES = 2_000_000
MAX_TRACK = 300_000


def checksum(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def choose(topics, role, requested):
    choices = [
        name
        for name, item in topics.items()
        if item["type"] == TYPES[role] and item["cdr"] and item["count"]
    ]
    if requested is not None and requested in choices:
        return requested
    if requested is None and len(choices) == 1:
        return choices[0]
    raise ValueError(f"Select one populated CDR --{role}-topic. Candidates: {choices}")


def inspect(db, scan, odom, imu=None):
    tables = {r[1] for r in db.execute("PRAGMA main.table_list") if r[2] == "table"}
    if not {"topics", "messages"} <= tables:
        raise ValueError("Expected rosbag2 SQLite tables")
    topics = {}
    ids = {}
    for key, name, kind, encoding in db.execute(
        "SELECT id,name,type,serialization_format FROM topics"
    ):
        if (
            len(topics) >= 512
            or not isinstance(key, int)
            or key in ids
            or not guard.matches(name, guard.TOPIC)
            or len(name) > 256
            or name in topics
            or not guard.matches(kind, r"[a-zA-Z0-9_/]{1,256}")
        ):
            raise ValueError("Invalid or duplicate ROS topic")
        topics[name] = {"type": kind, "cdr": encoding == "cdr", "count": 0}
        ids[key] = name
    total = db.execute("SELECT count(*) FROM messages").fetchone()[0]
    if not 0 < total <= MAX_MESSAGES:
        raise ValueError("Message count outside preflight budget")
    for key, count in db.execute("SELECT topic_id,count(*) FROM messages GROUP BY topic_id"):
        if key not in ids:
            raise ValueError("Unmapped message channel")
        topics[ids[key]]["count"] = count
    mapping = {k: choose(topics, k, v) for k, v in (("scan", scan), ("odom", odom))}
    if imu is not None:
        mapping["imu"] = choose(topics, "imu", imu)
    wanted = {i: k for i, n in ids.items() for k, topic in mapping.items() if topic == n}
    tracks = {role: [] for role in mapping}
    first = last = previous_id = None
    query = """SELECT id,topic_id,timestamp,
             CASE WHEN topic_id IN (?,?,?) THEN substr(data,1,12) END
             FROM messages ORDER BY id"""
    bindings = tuple(wanted) if imu is not None else (*wanted, None)
    for row, channel, t, data in db.execute(query, bindings):
        if (
            not isinstance(t, int)
            or t < 0
            or (last is not None and t < last)
            or not isinstance(row, int)
            or (previous_id is not None and row <= previous_id)
        ):
            raise ValueError("Invalid message id or regressing recorder clock")
        if first is None:
            first = t
        last = t
        previous_id = row
        if channel in wanted:
            track = tracks[wanted[channel]]
            if len(track) >= MAX_TRACK or not isinstance(data, bytes):
                raise ValueError("Invalid or oversized track")
            stamp = header_ns(data)
            track.append(Point(row, t - first, stamp if stamp and stamp > 0 else None))
    if any(len(v) < 2 or len(v) != topics[mapping[k]]["count"] for k, v in tracks.items()):
        raise ValueError("Incomplete timing tracks")
    return {
        "messages": total,
        "span_ns": last - first,
        "topics": topics,
        "mapping": mapping,
    }, tracks


def read_bag(path, scan=None, odom=None, expected=None, *, imu=None):
    path = path.resolve(strict=True)
    if not path.is_file() or path.stat().st_size > 2 * 1024**3:
        raise ValueError("Expected a closed DB3 file up to 2 GiB")

    def state():
        if any(path.with_name(path.name + s).exists() for s in ("-wal", "-journal", "-shm")):
            raise ValueError("Use a finalized recording without SQLite sidecars")
        stat = path.stat()
        return stat.st_size, stat.st_mtime_ns, stat.st_ino

    before = state()
    digest = checksum(path)
    if expected and digest != expected:
        raise ValueError("Recording digest mismatch")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA query_only=ON")
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 64 * 1024**2)
        deadline = monotonic() + 60
        db.set_progress_handler(lambda: int(monotonic() > deadline), 10000)
        info, tracks = inspect(db, scan, odom, imu)
    if before != state():
        raise ValueError("Recording changed during inspection")
    return dict(info, sha256=digest), tracks

"""Read finalized rosbag2 SQLite files using only explicitly selected motion channels."""

import hashlib
import re
import sqlite3
import struct
from contextlib import closing
from pathlib import Path
from time import monotonic

from nav2_triage.application.ports import InputError
from nav2_triage.domain.evidence import Velocity
from nav2_triage.domain.motion import ODOMETRY, TWIST_TYPES
from nav2_triage.domain.motion_review import Point, Recording, Track


def _motion(data: bytes, kind: str) -> tuple[Velocity, int | None]:
    """CDR v1. Align relative to the payload, never use the bag's executable type support."""
    if data[:4] not in (b"\x00\x01\x00\x00", b"\x00\x00\x00\x00"):
        raise ValueError("Unsupported encapsulation")
    order = "<" if data[1] else ">"
    payload = memoryview(data)[4:]
    offset = 0
    header = None
    if kind != TWIST_TYPES[0]:
        sec, ns = struct.unpack_from(order + "iI", payload)
        if ns >= 1_000_000_000:
            raise ValueError("Invalid stamp")
        header = sec * 1_000_000_000 + ns
        offset = 8
        for _ in range(2 if kind == ODOMETRY else 1):
            offset = (offset + 3) & ~3
            length = struct.unpack_from(order + "I", payload, offset)[0]
            offset += 4 + length
            if not 1 <= length <= 4096 or offset > len(payload) or payload[offset - 1] != 0:
                raise ValueError("Invalid frame")
        offset = (offset + 7) & ~7
    if kind == ODOMETRY:
        offset += (7 + 36) * 8  # PoseWithCovariance
    if len(payload) != offset + 48 + (36 * 8 if kind == ODOMETRY else 0):
        raise ValueError("Unexpected motion layout")
    x, y, _, _, _, yaw = struct.unpack_from(order + "6d", payload, offset)
    return Velocity(linear_x_m_s=x, linear_y_m_s=y, angular_z_rad_s=yaw), header


def _tracks(db: sqlite3.Connection) -> dict[int, Track]:
    tables = {r[1] for r in db.execute("PRAGMA main.table_list") if r[2] == "table"}
    if not {"topics", "messages"} <= tables:
        raise ValueError("Missing rosbag2 tables")
    total = db.execute("SELECT count(*) FROM messages").fetchone()[0]
    if not 0 < total <= 2_000_000:
        raise ValueError("Message budget")
    result: dict[int, Track] = {}
    names: set[str] = set()
    for key, name, kind, encoding in db.execute(
        "SELECT id,name,type,serialization_format FROM topics ORDER BY id LIMIT 513"
    ):
        if (
            not isinstance(key, int)
            or key in result
            or len(result) >= 512
            or not isinstance(name, str)
            or name in names
            or not re.fullmatch(r"/[a-zA-Z0-9_/]{1,511}", name)
            or not isinstance(kind, str)
            or not re.fullmatch(r"[a-zA-Z0-9_/]{1,256}", kind)
        ):
            raise ValueError("Ambiguous topic")
        names.add(name)
        result[key] = Track(topic=name, message_type=kind, count=0, cdr=encoding == "cdr")
    for index, count in db.execute("SELECT topic_id,count(*) FROM messages GROUP BY topic_id"):
        if not isinstance(index, int) or index not in result:
            raise ValueError("Unknown topic")
        result[index] = result[index].model_copy(update={"count": count})
    return result


def _read(db: sqlite3.Connection, digest: str, command: str | None, odom: str | None) -> Recording:
    tracks = _tracks(db)
    points: dict[int, list[Point]] = {}
    if command is not None and odom is not None:
        for topic, kinds in ((command, TWIST_TYPES), (odom, (ODOMETRY,))):
            match = next(
                (
                    k
                    for k, t in tracks.items()
                    if t.topic == topic and t.cdr and t.count and t.message_type in kinds
                ),
                None,
            )
            if match is None:
                raise InputError(
                    "invalid_motion_pair",
                    "Choose populated CDR Twist or TwistStamped and Odometry topics",
                )
            if tracks[match].count > 100_000:
                raise InputError(
                    "track_limit", "Select a shorter recording (100,000 messages per track)"
                )
            points[match] = []
        previous: int | None = None
        last_time = -1
        for row, key, stamp, data in db.execute(
            "SELECT id,topic_id,timestamp,CASE WHEN length(data)<=16384 THEN data END "
            "FROM messages WHERE topic_id IN (?,?) ORDER BY id",
            tuple(points),
        ):
            if (
                not isinstance(row, int)
                or (previous is not None and row <= previous)
                or not isinstance(stamp, int)
                or stamp < 0
                or not isinstance(data, bytes)
            ):
                raise ValueError("Invalid motion message")
            if stamp < last_time:
                raise InputError(
                    "recording_clock_regression", "Selected timestamps regress in message ID order"
                )
            previous, last_time = row, stamp
            points[key].append(Point(row, stamp, *_motion(data, tracks[key].message_type)))
        if any(len(value) != tracks[k].count for k, value in points.items()):
            raise ValueError("Missing motion data")
    pair = list(points.values())
    return Recording(
        digest,
        tuple(tracks.values()),
        tuple(pair[0]) if pair else (),
        tuple(pair[1]) if pair else (),
    )


def read_db3(path: Path, command: str | None, odom: str | None) -> Recording:
    if (
        str(path).startswith(("//", "\\\\"))
        or path.is_symlink()
        or path.suffix.lower() != ".db3"
        or not path.is_file()
    ):
        raise InputError("invalid_path", "Expected a local finalized ROS 2 DB3 file")
    path = path.resolve()

    def state() -> tuple[int, int, int]:
        if any(path.with_name(path.name + s).exists() for s in ("-journal", "-shm", "-wal")):
            raise InputError("active_db3", "Close the recorder and finalize the DB3 first")
        stat = path.stat()
        if stat.st_size > 2 * 1024**3:
            raise InputError("recording_limit", "Expected a DB3 up to 2 GiB")
        return stat.st_size, stat.st_mtime_ns, stat.st_ino

    before = state()
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 64 * 1024**2)
            deadline = monotonic() + 60
            db.set_progress_handler(lambda: int(monotonic() > deadline), 10000)
            result = _read(db, digest, command, odom)
    except (ValueError, struct.error, sqlite3.Error) as exc:
        raise InputError(
            "invalid_db3", "Invalid rosbag2 database, track layout or recording budget exceeded"
        ) from exc
    if state() != before:
        raise InputError("recording_changed", "DB3 changed during inspection")
    return result

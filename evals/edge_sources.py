"""Reduce verified station captures and campaigns to the same two timing tracks."""

import json
from zipfile import ZipFile

from mcap.records import Channel, Message

from edge.live import binding
from edge.quality import header_ns
from evals.edge_library import Event, Review, Sample, fingerprint
from nav2_triage.adapters.recording.scan import DigestStream, records
from scripts.edge_station import verify
from scripts.evaluate_edge import recordings_with_odometry

MS = 1_000_000


def station(folder, pin, origin="lab"):
    link = verify(folder, pin)
    issues = set()
    frames = []
    peers = []
    topics = {}
    with ZipFile(folder / "incident.zip") as archive:
        task = json.loads(archive.read("task.json"))
        status = json.loads(archive.read("status.json"))
        names = binding(task)
        if not names:
            raise ValueError("LaserScan and Odometry roles required")
        if origin not in ("lab", "field") or (
            origin == "field"
            and (
                status["mode"] != "ros2"
                or task["device_id"] == "test-87"
                or any(t.startswith("/ea_fixture/") for t in names.values())
            )
        ):
            raise ValueError("Expected a field ROS 2 station, not replay or fixture")
        if status["state"] != "completed":
            issues.add("partial")
        if "quality.json" not in archive.namelist():
            issues.add("no_quality")
        else:
            quality = json.loads(archive.read("quality.json"))
            if quality.get("window"):
                issues.add("triggered_window")
            for ch in quality["channels"]:
                if ch["role"] in names:
                    qos = ch.get("qos") or {}
                    if qos.get("reported_lost") or qos.get("incompatible_seen"):
                        issues.add("qos_loss")
        first = last = None
        with archive.open(status["artifact"]["path"]) as src, DigestStream(src) as stream:
            for item in records(stream):
                if isinstance(item, Channel):
                    topics[item.id] = item.topic
                if not isinstance(item, Message):
                    continue
                if first is None:
                    first = item.log_time
                if last is not None and item.log_time < last:
                    raise ValueError("MCAP log time regressed")
                last = item.log_time
                at = (last - first) // MS
                topic = topics[item.channel_id]
                if topic == names["observation"]:
                    stamp = header_ns(item.data)
                    if not stamp or stamp < MS:
                        issues.add("invalid_stamp")
                    frames.append((at, max(0, stamp or 0) // MS))
                elif topic == names["odometry"]:
                    peers.append(at)
                if len(frames) > 150000 or len(peers) > 300000:
                    raise ValueError("Timing sample too large")
            if stream.digest.hexdigest() != link["recording_sha256"] or first is None:
                raise ValueError("Recording changed")
        if any(
            status["counts"][names[role]] != n
            for role, n in (("observation", len(frames)), ("odometry", len(peers)))
        ):
            raise ValueError("Track count mismatch")
    return Sample(
        recording=link["recording_sha256"],
        archive=link["archive_sha256"],
        case=link["case_id"],
        revision=link["revision_id"],
        origin=origin,
        device=task["device_id"],
        length_ms=(last - first) // MS + 1,
        frames=tuple(frames),
        odometry=tuple(peers),
        limitations=tuple(sorted(issues)),
    )


def simulation(folder):
    for (identity, frames, labels, _), peers in recordings_with_odometry(folder):
        start = identity["start_ms"]
        sample = Sample(
            recording=identity["recording_sha256"],
            archive=identity["campaign_sha256"],
            case=None,
            revision=None,
            origin="simulation",
            device="gazebo-corridor",
            length_ms=identity["end_ms"] - start,
            frames=tuple((t - start, s) for t, s in frames),
            odometry=tuple(t - start for t in peers),
        )
        review = Review(
            sample=fingerprint(sample),
            previous=None,
            reviewer="simulator",
            reference="bench-event",
            verdict="events",
            events=tuple(
                Event(kind=e.kind, start_ms=e.start_ms - start, end_ms=e.end_ms - start)
                for e in labels
            ),
        )
        review.check(sample, None)
        yield sample, review

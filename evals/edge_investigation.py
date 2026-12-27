"""Run the same bounded harness against immutable, row-addressed timing scopes."""

from bisect import bisect_left, bisect_right
from collections import Counter

from edge.timing import MS
from nav2_triage.adapters.models.sensor import SensorPlanner
from nav2_triage.application.sensor_review import LIMITS, Window, investigate
from nav2_triage.diagnostics.sensor_timing import Track

MAX_REVIEWS = 256


def density(track, start, end):
    bins = [0] * 96
    values = track.times
    for t in values[bisect_right(values, start) : bisect_left(values, end)]:
        bins[(t - start) * len(bins) // (end - start)] += 1
    return bins


def review(row, tracks, config, focus=None):
    source = row["source"]
    topics = source["mapping"]
    by_id = {p.row: p for p in tracks["scan"]}
    odom = Track(tracks["odom"])
    imu = Track(tracks["imu"]) if "imu" in tracks else None
    events = sorted(
        row["intervals"], key=lambda e: (-max(e["record_ms"], e["header_ms"] or 0), e["rows"][0])
    )
    if focus is not None:
        events = [e for e in events if e["rows"][0] == focus]
        if not events:
            raise ValueError("Focus must match the first scan row of a flagged interval")
    reviews = []
    for e in events[:MAX_REVIEWS]:
        a, b = (by_id[i] for i in e["rows"])
        window = Window(
            source["sha256"],
            topics["scan"],
            topics["odom"],
            topics.get("imu"),
            a,
            b,
            config.silence_ms * MS,
        )
        if window.pattern != e["class"]:
            raise ValueError("Preflight evidence changed")
        trace, finding = investigate(window, odom, imu, SensorPlanner())
        series = {}
        for key, track in (("odom", odom), ("imu", imu)):
            if track and any(r.tool == key + "_continuity" for r in trace.receipts):
                series[key] = density(track, a.log, b.log)
        reviews.append(
            {
                "rows": e["rows"],
                "start_ns": a.log,
                "next_ns": b.log,
                "finding": finding,
                "window_short": e["next_outside_window"],
                "density": series,
                "scope": trace.scope.model_dump(),
                "run_id": trace.run_id,
                "calls": [
                    r.model_dump(mode="json", exclude={"elapsed_ms"}) for r in trace.receipts
                ],
                "accepted": trace.accepted.model_dump(mode="json"),
            }
        )
    return {
        "id": row["id"],
        "sha256": source["sha256"],
        "mapping": topics,
        "flagged": len(row["intervals"]),
        "unreviewed": len(row["intervals"]) - len(reviews),
        "findings": dict(Counter(r["finding"] for r in reviews)),
        "reviews": reviews,
    }


def report(data, records):
    return {
        "schema_version": "edge-investigation/v1",
        "scope": "offline_unlabelled",
        "admission_eligible": False,
        "model": SensorPlanner.model_id,
        "limits": LIMITS.model_dump(),
        "max_reviews_per_recording": MAX_REVIEWS,
        "window": data["window"],
        "recordings": records,
    }

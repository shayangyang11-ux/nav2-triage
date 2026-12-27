"""Separate bag timing, source stamps, and reference-channel continuity."""

from bisect import bisect_left, bisect_right
from itertools import pairwise
from statistics import median

from edge.timing import MS


def distribution(ns):
    if not ns:
        return None
    values = sorted(ns)
    return {
        "median_ms": median(values) / MS,
        "p99_ms": values[(len(values) * 99 - 1) // 100] / MS,
        "max_ms": values[-1] / MS,
    }


def describe(track, span, threshold):
    logs = [b.log - a.log for a, b in pairwise(track)]
    stamps = [b.stamp - a.stamp for a, b in pairwise(track) if a.stamp and b.stamp]
    return {
        "count": len(track),
        "first_ms": track[0].log / MS,
        "trailing_ms": (span - track[-1].log) / MS,
        "record": distribution(logs),
        "header": distribution([d for d in stamps if d > 0]),
        "invalid": sum(not p.stamp for p in track),
        "repeated": stamps.count(0),
        "backwards": sum(d < 0 for d in stamps),
        "under_1ms": sum(d < MS for d in logs),
        "record_gaps": sum(d >= threshold for d in logs),
        "header_gaps": sum(d >= threshold for d in stamps),
    }


def interval(a, b, threshold):
    recorded = b.log - a.log
    header = b.stamp - a.stamp if a.stamp and b.stamp else None
    if recorded >= threshold:
        if header is None or header <= 0:
            return "unknown", header
        return ("both" if header >= threshold else "record_only"), header
    if header is not None and header >= threshold:
        return "header_only", header
    return None, header


def analyze(name, info, tracks, config):
    if config.silence_ms is None:
        raise ValueError("Preflight requires an observation silence threshold")
    limit = config.silence_ms * MS
    summary = {k: describe(t, info["span_ns"], limit) for k, t in tracks.items()}
    counts = dict(record_only=0, both=0, header_only=0, unknown=0)
    peer = [p.log for p in tracks["odom"]]
    events = []
    for a, b in pairwise(tracks["scan"]):
        kind, delta = interval(a, b, limit)
        if not kind:
            continue
        counts[kind] += 1
        # Compare only differences on the same clock. No header/log offset assumption.
        left, right = bisect_right(peer, a.log), bisect_left(peer, b.log)
        middle = peer[left:right]
        max_silence = max(y - x for x, y in pairwise([a.log, *middle, b.log]))
        events.append(
            {
                "class": kind,
                "rows": [a.row, b.row],
                "start_ms": a.log / MS,
                "next_ms": b.log / MS,
                "record_ms": (b.log - a.log) / MS,
                "header_ms": delta / MS if delta is not None else None,
                "odom_between": len(middle),
                "odom_max_silence_ms": max_silence / MS,
                "odom_covers_interval": a.log >= peer[0] and b.log <= peer[-1],
                "next_outside_window": (b.log - a.log) >= (config.silence_ms + config.post_ms) * MS,
            }
        )
    # A tail with no next frame cannot be treated as a recovered gap.
    tail = info["span_ns"] - tracks["scan"][-1].log
    risks = []
    if counts["record_only"] or counts["header_only"]:
        risks.append("clock_disagreement")
    if any(t["invalid"] or t["backwards"] or t["repeated"] for t in summary.values()):
        risks.append("stamp_quality")
    if summary["scan"]["under_1ms"] * 2 >= len(tracks["scan"]) - 1:
        risks.append("burst")
    if any(e["next_outside_window"] for e in events):
        risks.append("window_short")
    if tail >= limit:
        risks.append("open_tail")
    return {
        "id": name,
        "source": info,
        "tracks": summary,
        "classes": counts,
        "intervals": events,
        "risks": risks,
        "outside_window": sum(e["next_outside_window"] for e in events),
        "status": "review" if risks or events else "no_gap_observed",
    }

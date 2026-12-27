"""Paired offline replay. A failed candidate gets no detection or retention credit."""

import math
import tracemalloc
from dataclasses import asdict
from statistics import median
from time import perf_counter_ns

from edge.linear import LinearDetector
from edge.sensing import Detector, Rules, ticks
from evals.edge_retention import POLL_MS, retain, summarize
from evals.edge_timing import Alert

KINDS = ("header_repeated", "arrival_gap")


def dispatch(detector: Detector, stream):
    alerts = []
    for tick in stream:
        kind = detector.step(tick)
        if kind is not None:
            if kind not in KINDS:
                raise ValueError("Unknown detector output")
            alerts.append(Alert(kind, tick.at_ms))
    return alerts


def measure(factory, stream):
    """Independent reruns keep tracing overhead out of the timing distribution."""
    detector = factory()
    durations = []
    for tick in stream:
        start = perf_counter_ns()
        detector.step(tick)
        durations.append(perf_counter_ns() - start)
    durations.sort()
    if tracemalloc.is_tracing():
        peak = None
    else:
        tracemalloc.start()
        try:
            detector = factory()
            for tick in stream:
                detector.step(tick)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    return {
        "ticks": len(stream),
        "p95_ns": durations[math.ceil(len(stream) * 0.95) - 1],
        "peak_python_bytes": peak,
    }


def compare(recording, odometry, candidate, config, limits, folder, verify, *, profile=True):
    info, frames, _, _ = recording
    stream = tuple(ticks(frames, odometry, info["start_ms"], info["end_ms"], POLL_MS))

    def rules():
        return Rules(config.repeat_ms, config.silence_ms)

    # Finish the authoritative artifacts before opening the shadow path.
    reference = dispatch(rules(), stream)
    baseline = retain(recording, reference, config, limits, folder / "rules", verify)
    perf = {"rules": measure(rules, stream)} if profile else {}
    result = {
        "rules": baseline,
        "candidate": None,
        "fallback": "model_unavailable",
        "odometry_frames": len(odometry),
        "ticks": len(stream),
    }
    if candidate is None:
        return result, perf
    try:
        predicted = dispatch(candidate(), stream)
        if profile:
            perf["candidate"] = measure(candidate, stream)
    except Exception:
        # A failed inference invalidates this whole candidate run, including earlier alerts.
        result["fallback"] = "inference_failed"
        return result, perf
    result["candidate"] = retain(recording, predicted, config, limits, folder / "candidate", verify)
    result["fallback"] = None
    return result, perf


def metrics(rows):
    summary = summarize(rows)
    events = [e for row in rows for e in row["events"]]
    summary["by_kind"] = {}
    for kind in KINDS:
        group = [e for e in events if e["label"]["kind"] == kind]
        delays = [e["delay_ms"] for e in group if e["delay_ms"] is not None]
        summary["by_kind"][kind] = {
            "events": len(group),
            "hits": len(delays),
            "median_ms": median(delays) if delays else None,
            "max_ms": max(delays, default=None),
            "retained": sum(e["covered_by"] is not None for e in group),
        }
    return summary


def probes(config, model):
    """Independent synthetic challenges. Never mix these counts into Gazebo scores."""
    results = []
    for name, period, missing_scan, missing_odom in (
        ("slow_healthy", 500, False, False),
        ("scan_only", 100, True, False),
        ("shared_pause", 100, True, True),
    ):
        start = 12 * period
        stop = start + 600
        end = stop + period * 8
        frames = [
            (t, t + 1) for t in range(0, end, period) if not missing_scan or not start <= t < stop
        ]
        peers = [t for t in range(0, end, 20) if not missing_odom or not start <= t < stop]
        stream = tuple(ticks(frames, peers, 0, end, POLL_MS))
        entry = {
            "name": name,
            "period_ms": period,
            "calibrated_silence_ms": 4 * period,
            "gap_ms": [start, stop] if missing_scan else None,
        }
        for key, detector in (
            ("rules", Rules(config.repeat_ms, config.silence_ms)),
            ("calibrated", Rules(config.repeat_ms, 4 * period)),
            ("candidate", LinearDetector(model) if model else None),
        ):
            if not detector:
                entry[key] = None
                continue
            alerts = dispatch(detector, stream)
            entry[key] = {
                "alerts": [asdict(a) for a in alerts],
                "gap_delay_ms": next(
                    (
                        a.at_ms - start
                        for a in alerts
                        if missing_scan and a.kind == "arrival_gap" and start <= a.at_ms < stop
                    ),
                    None,
                ),
            }
        results.append(entry)
    return results

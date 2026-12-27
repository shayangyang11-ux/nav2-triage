"""Run the same bounded harness against immutable, row-addressed timing scopes."""

from bisect import bisect_left, bisect_right
from collections import Counter

from edge.timing import MS
from nav2_triage.adapters.models.sensor import SensorPlanner
from nav2_triage.application.sensor_review import LIMITS, Window, investigate
from nav2_triage.diagnostics.sensor_timing import FOLLOW_PAIRS, Track
from nav2_triage.harness.protocol import Inspect

MAX_REVIEWS = 256


class FixedChecks(SensorPlanner):
    """Same scope, guards and final decision. Visit every eligible check in catalogue order."""

    model_id = "sensor_all_checks_v2"
    filter_pattern = False

    def select(self, context):
        for spec in context.tools:
            if (
                self.filter_pattern
                and spec.name == "scan_followup"
                and context.receipts[0].result.get("pattern") != "record_only"
            ):
                continue
            return Inspect(kind="inspect", tool=spec.name, arguments=context.scope)
        return super().select(context.model_copy(update={"guidance": None}))


class ClockRule(FixedChecks):
    """A single if statement on the scan pair, without feedback from peers."""

    model_id = "sensor_clock_rule_v2"
    filter_pattern = True


def compare(window, odom, imu, trace, finding, baseline):
    fixed, verdict = investigate(window, odom, imu, baseline)
    results = {r.tool: r.result for r in fixed.receipts}
    return {
        "model": fixed.model_id,
        "run_id": fixed.run_id,
        "finding": verdict,
        "tools": [r.tool for r in fixed.receipts],
        "evidence_ids": {k: list(v.evidence_ids) for k, v in results.items()},
        "same_decision": finding == verdict and fixed.accepted.kind == trace.accepted.kind,
        "same_common_results": all(results.get(r.tool) == r.result for r in trace.receipts),
        "adaptive_calls": trace.metrics.executions,
        "fixed_calls": fixed.metrics.executions,
        "adaptive_result_bytes": sum(
            len(r.result.model_dump_json().encode()) for r in trace.receipts
        ),
        "fixed_result_bytes": sum(len(r.result.model_dump_json().encode()) for r in fixed.receipts),
    }


def density(track, start, end):
    bins = [0] * 96
    values = track.times
    for t in values[bisect_right(values, start) : bisect_left(values, end)]:
        bins[(t - start) * len(bins) // (end - start)] += 1
    return bins


def review(row, tracks, config, focus=None, compare_policy=False):
    source = row["source"]
    topics = source["mapping"]
    scans = tracks["scan"]
    positions = {p.row: i for i, p in enumerate(scans)}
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
        left, right = (positions[i] for i in e["rows"])
        if right != left + 1:
            raise ValueError("Expected adjacent scan rows")
        a, b = scans[left], scans[right]
        limit = config.silence_ms * MS
        tail = tuple(
            p
            for p in scans[right + 1 : right + 1 + FOLLOW_PAIRS]
            if p.log <= b.log + FOLLOW_PAIRS * limit
        )
        window = Window(
            source["sha256"],
            topics["scan"],
            topics["odom"],
            topics.get("imu"),
            a,
            b,
            limit,
            tail,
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
                "plans": [
                    event.guidance.model_dump(mode="json")
                    for event in trace.events
                    if event.kind == "request" and event.guidance
                ],
                "comparison": {
                    name: compare(window, odom, imu, trace, finding, baseline)
                    for name, baseline in (("all", FixedChecks()), ("clock", ClockRule()))
                }
                if compare_policy
                else None,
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
        "compare_policy": compare_policy,
        "flagged": len(row["intervals"]),
        "unreviewed": len(row["intervals"]) - len(reviews),
        "findings": dict(Counter(r["finding"] for r in reviews)),
        "reviews": reviews,
    }


def summarize(records, name):
    pairs = [r["comparison"][name] for rec in records for r in rec["reviews"]]
    return {
        "pairs": len(pairs),
        "decision_mismatches": sum(not p["same_decision"] for p in pairs),
        "evidence_mismatches": sum(not p["same_common_results"] for p in pairs),
        **{
            key: sum(p[key] for p in pairs)
            for key in (
                "adaptive_calls",
                "fixed_calls",
                "adaptive_result_bytes",
                "fixed_result_bytes",
            )
        },
    }


def report(data, records):
    summary = None
    if records and all(record["compare_policy"] for record in records):
        summary = {name: summarize(records, name) for name in ("all", "clock")}
    return {
        "schema_version": "edge-investigation/v2",
        "comparison": summary,
        "scope": "offline_unlabelled",
        "admission_eligible": False,
        "model": SensorPlanner.model_id,
        "limits": LIMITS.model_dump(),
        "max_reviews_per_recording": MAX_REVIEWS,
        "window": data["window"],
        "recordings": records,
    }

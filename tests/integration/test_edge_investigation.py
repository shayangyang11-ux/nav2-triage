"""EA-010 co-silence, evidence boundaries and offline reproduction."""

import json
import sqlite3
import struct
from contextlib import closing
from dataclasses import replace

import pytest

from nav2_triage.adapters.models.sensor import SensorPlanner
from nav2_triage.application.sensor_review import Window, investigate
from nav2_triage.diagnostics.sensor_timing import Point, Track
from nav2_triage.harness.protocol import Citation, Inspect, Submit
from scripts.edge_preflight import run


def track(*times):
    return Track([Point(i, t, t + 10) for i, t in enumerate(times, 1)])


def window(imu=True, stamp=1001):
    return Window(
        "a" * 64,
        "/laser",
        "/odom",
        "/imu" if imu else None,
        Point(1, 100, 1),
        Point(20, 1100, stamp),
        400,
    )


def test_three_way_intersection_not_separate_gaps():
    odom = track(0, 100, 200, 700, 800, 900, 1000, 1100)
    disjoint = track(0, 100, 200, 300, 400, 500, 600, 1100)
    trace, decision = investigate(window(), odom, disjoint, SensorPlanner())
    assert decision == "split_paths" and trace.accepted.kind == "collect"
    assert trace.receipts[-1].result.get("overlap_ns") == "100"
    aligned = track(0, 100, 200, 300, 800, 900, 1000, 1100)
    trace, decision = investigate(window(), odom, aligned, SensorPlanner())
    assert decision == "shared_stamps" and trace.receipts[-1].result.get("overlap_ns") == "400"
    assert investigate(window(stamp=80), odom, aligned, SensorPlanner())[1] == "shared_gap"
    assert investigate(window(False), odom, None, SensorPlanner())[1] == "shared_stamps"
    delayed = Track([Point(i, p.log, 10 + i) for i, p in enumerate(odom.points)])
    assert investigate(window(False), delayed, None, SensorPlanner())[1] == "shared_gap"
    assert trace.metrics.executions == 4 and len(trace.accepted.citations) == 4
    assert trace.accepted.citations[-1].evidence_ids == trace.receipts[-1].result.evidence_ids


def test_coverage_and_clock_guards():
    first = track(0, 100, 200, 300, 400, 500, 600, 700, 800, 900, 1000, 1100)
    assert investigate(window(False), first, None, SensorPlanner())[1] == "scan_gap"
    assert investigate(window(False, 80), first, None, SensorPlanner())[1] == "record_gap"
    for bad in (
        track(200, 300, 400),
        track(0, 600, 1200),
        track(0, 450, 500, 600, 700, 800, 900, 1000, 1100),
    ):
        assert investigate(window(False), bad, None, SensorPlanner())[1] == "reference_coverage"
    trace, decision = investigate(window(False, None), first, None, SensorPlanner())
    assert decision == "source_clock" and len(trace.receipts) == 1
    assert (
        investigate(window(), first, track(0, 100, 200, 700, 800, 900, 1100), SensorPlanner())[1]
        == "split_paths"
    )


def test_verifier_rejects_invented_cause_and_omitted_calls():
    class Guess(SensorPlanner):
        def select(self, context):
            proposal = super().select(context)
            if isinstance(proposal, Submit):
                return Submit(kind="submit", verdict="hardware_fault", citations=proposal.citations)
            return proposal

    class Skip(SensorPlanner):
        def select(self, context):
            return Submit(kind="submit", verdict="scan_gap", citations=())

    for model in (Guess(), Skip()):
        with pytest.raises(ValueError, match="correction_limit"):
            investigate(window(False), track(*range(0, 1200, 100)), None, model)


def test_cli_rows_replay_and_changed_evidence(tmp_path):
    path = tmp_path / "local.db3"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
        CREATE TABLE topics(id INTEGER PRIMARY KEY,name TEXT,type TEXT,serialization_format TEXT);
        CREATE TABLE messages(id INTEGER PRIMARY KEY,topic_id INTEGER,timestamp INTEGER,data BLOB);
        INSERT INTO topics VALUES(1,'/laser','sensor_msgs/msg/LaserScan','cdr'),
          (2,'/wheel','nav_msgs/msg/Odometry','cdr'),(3,'/aux','sensor_msgs/msg/Imu','cdr');
        """)
        for t in range(0, 1101, 100):
            for topic in [1, 2, 3] if t in (0, 1000) else [2, 3]:
                db.execute(
                    "INSERT INTO messages(topic_id,timestamp,data) VALUES(?,?,?)",
                    (
                        topic,
                        t * 1000000,
                        struct.pack("<Iii", 256, 30 + t // 1000, t % 1000 * 1000000),
                    ),
                )
    args = dict(bag=path, imu="/aux", focus=1, investigate=True, compare_policy=True)
    out = tmp_path / "result"
    run(out, **args)
    run(out, **args, verify=True)
    html = (out / "investigation.html").read_text("utf8")
    assert 'data-case="scan_gap"' in html and "/aux" in html
    comparison = json.loads((out / "investigation.json").read_bytes())["comparison"]
    assert comparison["all"]["fixed_calls"] == 4
    assert comparison["clock"]["fixed_calls"] == comparison["all"]["adaptive_calls"] == 3
    assert not any(
        p["decision_mismatches"] or p["evidence_mismatches"] for p in comparison.values()
    )
    with pytest.raises(ValueError, match="Focus"):
        run(tmp_path / "bad", **{**args, "focus": 2})
    (out / "investigation.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="mismatch"):
        run(out, **args, verify=True)


@pytest.mark.parametrize(
    ("tail", "state"),
    [
        ([(1100, 180), (1150, 280), (1200, 380)], "compressed"),
        ([(1100, 180), (1151, 280), (1200, 380)], "not_compressed"),
        ([(1100, 180), (1150, 280)], "short"),
        ([(1100, 180), (1150, 180), (1200, 380)], "stamp_conflict"),
        ([(1100, 180), (1150, None), (1200, 380)], "stamp_conflict"),
        ([(1100, 180), (1550, 280), (1600, 380)], "new_gap"),
    ],
)
def test_three_immediate_pairs_only(tail, state):
    w = replace(
        window(False, 80), followup=tuple(Point(i, t, s) for i, (t, s) in enumerate(tail, 21))
    )
    trace, verdict = investigate(w, track(*range(0, 1200, 100)), None, SensorPlanner())
    assert trace.receipts[-1].result.get("state") == state
    assert verdict == ("record_burst" if state == "compressed" else "record_gap")
    assert trace.scope.end_ns == str(tail[-1][0] + 1)
    assert trace.scope != window(False, 80).scope


def test_no_speculative_peer_access_and_reordered_calls():
    class ForbiddenTrack(Track):
        def inspect(self, *args):
            pytest.fail("Unused peer must remain unread")

    class ImuFirst(SensorPlanner):
        def select(self, context):
            if len(context.receipts) == 1:
                return Inspect(kind="inspect", tool="imu_continuity", arguments=context.scope)
            return super().select(context)

    missing = track(200, 300, 400)
    trace, verdict = investigate(window(), missing, ForbiddenTrack([]), SensorPlanner())
    assert verdict == "reference_coverage" and len(trace.receipts) == 2
    options = [e.guidance.options for e in trace.events if e.guidance]
    assert {o.tool for o in options[1]} == {"odom_continuity", "imu_continuity"}
    assert not options[-1]
    good = track(*range(0, 1200, 100))
    trace, verdict = investigate(window(), good, good, ImuFirst())
    assert verdict == "scan_gap" and trace.receipts[1].tool == "imu_continuity"


def test_followup_cannot_be_skipped_with_valid_prior_citations():
    class Shortcut(SensorPlanner):
        def select(self, context):
            if len(context.receipts) >= 2:
                refs = tuple(
                    Citation(call_id=r.call_id, evidence_ids=r.result.evidence_ids)
                    for r in context.receipts
                )
                return Submit(kind="submit", verdict="record_gap", citations=refs)
            return super().select(context)

    w = replace(window(False, 80), followup=())
    with pytest.raises(ValueError, match="correction_limit"):
        investigate(w, track(*range(0, 1200, 100)), None, Shortcut())
    with pytest.raises(ValueError, match="follow-up scope"):
        replace(w, followup=(Point(21, 2301, 90),))

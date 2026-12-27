"""Evidence-bound offline investigation of one DB3 scan interval."""

import hashlib
import json
from dataclasses import dataclass

from nav2_triage.diagnostics.sensor_timing import Point, Reference, Track, common_silence, delta
from nav2_triage.harness.events import Limits, Trace
from nav2_triage.harness.loop import Run
from nav2_triage.harness.policy import Registry, Tool
from nav2_triage.harness.protocol import (
    Collect,
    Fact,
    Final,
    Model,
    Receipt,
    Rejection,
    Result,
    Scope,
    Submit,
    ToolSpec,
)

LIMITS = Limits(steps=6, tools=4, wall_ms=10000, model_ms=2000)
NAMES = ("scan_clocks", "odom_continuity", "imu_continuity", "common_overlap")


def _digest(*values: object) -> str:
    return hashlib.sha256(
        json.dumps(values, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()


@dataclass(frozen=True)
class Window:
    recording: str
    scan_topic: str
    odom_topic: str
    imu_topic: str | None
    a: Point
    b: Point
    threshold_ns: int

    @property
    def scope(self) -> Scope:
        key = _digest(
            "timing/v1",
            self.recording,
            self.scan_topic,
            self.odom_topic,
            self.imu_topic,
            self.a.row,
            self.b.row,
            self.threshold_ns,
        )
        return Scope(recording_id=key, start_ns=str(self.a.log), end_ns=str(self.b.log + 1))

    @property
    def pattern(self) -> str:
        d = delta(self.a, self.b)
        if self.b.log - self.a.log < self.threshold_ns:
            if d is None or d < self.threshold_ns:
                raise ValueError("No timing anomaly in requested interval")
            return "header_only"
        if d is None or d <= 0:
            return "unknown"
        return "both" if d >= self.threshold_ns else "record_only"

    def result(self, name: str, *, partial: bool = False, **values: str | int | None) -> Result:
        facts = tuple(
            Fact(name=k, value="unknown" if v is None else str(v)) for k, v in values.items()
        )
        return Result(
            status="partial" if partial else "ok",
            facts=facts,
            evidence_ids=(_digest(self.scope.model_dump(), name, values),),
        )

    def reference(self, name: str, r: Reference) -> Result:
        gap = r.longest
        return self.result(
            name,
            partial=r.state not in ("continuous", "shared"),
            state=r.state,
            inside=r.count,
            stamp_issues=r.stamp_issues,
            before_row=gap.before.row if gap else None,
            after_row=gap.after.row if gap else None,
            overlap_ns=gap.duration if gap else None,
            overlap_start_ns=gap.left if gap else None,
            pair_record_ns=gap.after.log - gap.before.log if gap else None,
            pair_header_ns=delta(gap.before, gap.after) if gap else None,
        )


def _snapshot(w: Window, odom: Track, imu: Track | None) -> tuple[tuple[Result, ...], str]:
    if (imu is None) != (w.imu_topic is None) or w.threshold_ns <= 0 or w.a.log > w.b.log:
        raise ValueError("Invalid timing scope")
    pattern = w.pattern
    results = [
        w.result(
            NAMES[0],
            pattern=pattern,
            before_row=w.a.row,
            after_row=w.b.row,
            threshold_ns=w.threshold_ns,
            record_ns=w.b.log - w.a.log,
            header_ns=delta(w.a, w.b),
        )
    ]
    if pattern in ("unknown", "header_only"):
        return tuple(results), "source_clock"
    refs = [
        track.inspect(w.a.log, w.b.log, w.threshold_ns)
        for track in (odom, imu)
        if track is not None
    ]
    results.extend(w.reference(NAMES[i], ref) for i, ref in enumerate(refs, 1))
    if any(r.state not in ("continuous", "shared") for r in refs):
        return tuple(results), "reference_coverage"
    if all(r.state == "continuous" for r in refs):
        return tuple(results), "scan_gap" if pattern == "both" else "record_gap"
    if len(refs) == 2:
        if refs[0].state != refs[1].state:
            return tuple(results), "split_paths"
        pair = common_silence(*refs)
        overlap = pair[0] if pair else 0
        aligned = overlap >= w.threshold_ns
        results.append(
            w.result(
                NAMES[3],
                aligned="yes" if aligned else "no",
                overlap_ns=overlap,
                overlap_start_ns=max(pair[1].left, pair[2].left) if pair else None,
                odom_left=pair[1].before.row if pair else None,
                odom_right=pair[1].after.row if pair else None,
                odom_header_ns=delta(pair[1].before, pair[1].after) if pair else None,
                imu_left=pair[2].before.row if pair else None,
                imu_right=pair[2].after.row if pair else None,
                imu_header_ns=delta(pair[2].before, pair[2].after) if pair else None,
            )
        )
        if not aligned:
            return tuple(results), "split_paths"
        witnesses = pair[1:] if pair else ()
    else:
        witnesses = (refs[0].longest,) if refs[0].longest else ()
    if (
        pattern == "both"
        and witnesses
        and all((delta(gap.before, gap.after) or 0) >= w.threshold_ns for gap in witnesses)
    ):
        return tuple(results), "shared_stamps"
    return tuple(results), "shared_gap"


def investigate(w: Window, odom: Track, imu: Track | None, model: Model) -> tuple[Trace, str]:
    if model.accounting != "offline_bytes":
        raise ValueError("Timing review requires a local planner")
    results, expected = _snapshot(w, odom, imu)
    scope = w.scope

    def tool(i: int, r: Result) -> Tool:
        spec = ToolSpec(name=NAMES[i], requires=NAMES[:i])
        return Tool(spec, lambda scope: r)

    def verify(action: Final, receipts: tuple[Receipt, ...]) -> str | Rejection:
        if (
            tuple(r.tool for r in receipts) != NAMES[: len(results)]
            or tuple(r.result for r in receipts) != results
        ):
            return Rejection(code="incomplete_review")
        if expected in ("source_clock", "reference_coverage", "split_paths"):
            if isinstance(action, Collect) and action.need == expected:
                return expected
        elif isinstance(action, Submit) and action.verdict == expected:
            return expected
        return Rejection(code="unsupported_timing_claim")

    registry = Registry(
        tuple(tool(i, r) for i, r in enumerate(results)),
        eligible=lambda name, prior: len(prior) < len(results) and name == NAMES[len(prior)],
    )
    run = Run[str](
        run_id=scope.recording_id[:32],
        scope=scope,
        model=model,
        limits=LIMITS,
        registry=registry,
        allow=lambda name, s: s == scope and name in NAMES[: len(results)],
        verify=verify,
    )
    trace, finding = run.run()
    if not finding:
        raise ValueError(f"Unverified sensor review: {trace.reason}")
    return trace, finding

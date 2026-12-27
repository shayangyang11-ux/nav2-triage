"""Evidence-bound offline investigation of one DB3 scan interval."""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache, partial
from itertools import pairwise

from nav2_triage.application.sensor_planning import CLOCK, FOLLOW, JOINT, PEERS, guidance
from nav2_triage.diagnostics.sensor_timing import (
    FOLLOW_PAIRS,
    Gap,
    Point,
    Reference,
    Track,
    common_silence,
    delta,
    follow_state,
)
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

LIMITS = Limits(steps=6, tools=5, wall_ms=10000, model_ms=2000)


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
    followup: tuple[Point, ...] | None = None

    def __post_init__(self) -> None:
        tail = self.followup or ()
        if len(tail) > FOLLOW_PAIRS or any(
            x.row >= y.row or x.log > y.log or y.log > self.b.log + FOLLOW_PAIRS * self.threshold_ns
            for x, y in pairwise((self.b, *tail))
        ):
            raise ValueError("Invalid follow-up scope")

    @property
    def scope(self) -> Scope:
        key = _digest(
            "timing/v2",
            self.recording,
            self.scan_topic,
            self.odom_topic,
            self.imu_topic,
            self.a.row,
            self.b.row,
            self.threshold_ns,
            None if self.followup is None else [p.row for p in self.followup],
        )
        end = self.followup[-1] if self.followup else self.b
        return Scope(recording_id=key, start_ns=str(self.a.log), end_ns=str(end.log + 1))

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


def investigate(w: Window, odom: Track, imu: Track | None, model: Model) -> tuple[Trace, str]:
    if model.accounting != "offline_bytes":
        raise ValueError("Timing review requires a local planner")
    if (imu is None) != (w.imu_topic is None) or w.threshold_ns <= 0 or w.a.log > w.b.log:
        raise ValueError("Invalid timing scope")
    scope = w.scope
    peers = {PEERS[0]: odom}
    if imu is not None:
        peers[PEERS[1]] = imu

    @cache
    def reference(name: str) -> Reference:
        return peers[name].inspect(w.a.log, w.b.log, w.threshold_ns)

    @cache
    def common() -> tuple[int, Gap, Gap] | None:
        return common_silence(reference(PEERS[0]), reference(PEERS[1]))

    def clocks() -> Result:
        return w.result(
            CLOCK,
            pattern=w.pattern,
            before_row=w.a.row,
            after_row=w.b.row,
            threshold_ns=w.threshold_ns,
            record_ns=w.b.log - w.a.log,
            header_ns=delta(w.a, w.b),
        )

    def inspect_peer(name: str) -> Result:
        return w.reference(name, reference(name))

    def joint() -> Result:
        pair = common()
        overlap = pair[0] if pair else 0
        aligned = overlap >= w.threshold_ns
        return w.result(
            JOINT,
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

    def follow() -> Result:
        tail = w.followup or ()
        state = follow_state(w.b, tail, w.threshold_ns)
        facts: dict[str, int | None] = {}
        for i, (left, right) in enumerate(pairwise((w.b, *tail)), 1):
            facts[f"row_{i}"] = right.row
            facts[f"record_ns_{i}"] = right.log - left.log
            facts[f"header_ns_{i}"] = delta(left, right)
        return w.result(
            FOLLOW,
            partial=state not in ("compressed", "not_compressed"),
            state=state,
            pairs=len(tail),
            **facts,
        )

    checks: dict[str, Callable[[], Result]] = {}

    def tool(name: str, check: Callable[[], Result], needs: tuple[str, ...]) -> Tool:
        checks[name] = cache(check)

        def handler(scope: Scope) -> Result:
            if scope != w.scope:
                raise ValueError("Invalid tool scope")
            return checks[name]()

        return Tool(ToolSpec(name=name, requires=needs), handler)

    tools = [tool(CLOCK, clocks, ())]
    tools.extend(tool(name, partial(inspect_peer, name), (CLOCK,)) for name in peers)
    if imu is not None:
        tools.append(tool(JOINT, joint, PEERS))
    if w.followup is not None:
        tools.append(tool(FOLLOW, follow, (CLOCK,)))

    def eligible(name: str, prior: tuple[Receipt, ...]) -> bool:
        rows = {r.tool: r.result for r in prior}
        if name in rows:
            return False
        if name == CLOCK:
            return True
        if rows[CLOCK].get("pattern") not in ("both", "record_only"):
            return False
        return name != JOINT or all(rows[k].get("state") == "shared" for k in PEERS)

    def expected(executed: set[str]) -> str | None:
        # Verify against actual local observations, independent of guidance and call order.
        if CLOCK not in executed:
            return None
        if w.pattern in ("unknown", "header_only"):
            return "source_clock"
        refs = {name: reference(name) for name in peers if name in executed}
        if any(ref.state not in ("continuous", "shared") for ref in refs.values()):
            return "reference_coverage"
        if refs.keys() != peers.keys():
            return None
        if all(r.state == "continuous" for r in refs.values()):
            if w.pattern == "both":
                return "scan_gap"
            if w.followup is not None:
                if FOLLOW not in executed:
                    return None
                if follow_state(w.b, w.followup, w.threshold_ns) == "compressed":
                    return "record_burst"
            return "record_gap"
        if any(r.state != "shared" for r in refs.values()):
            return "split_paths"
        if imu is not None:
            if JOINT not in executed:
                return None
            pair = common()
            if not pair or pair[0] < w.threshold_ns:
                return "split_paths"
            witnesses = pair[1:]
        else:
            gap = refs[PEERS[0]].longest
            if not gap:
                return None
            witnesses = (gap,)
        if w.pattern == "both" and all(
            (delta(g.before, g.after) or 0) >= w.threshold_ns for g in witnesses
        ):
            return "shared_stamps"
        return "shared_gap"

    def verify(action: Final, receipts: tuple[Receipt, ...]) -> str | Rejection:
        executed = {r.tool for r in receipts}
        claim = expected(executed)
        if (
            not claim
            or len(receipts) != len(executed)
            or any(checks[r.tool]() != r.result for r in receipts)
        ):
            return Rejection(code="incomplete_review")
        if claim in ("source_clock", "reference_coverage", "split_paths"):
            if isinstance(action, Collect) and action.need == claim:
                return claim
        elif isinstance(action, Submit) and action.verdict == claim:
            return claim
        return Rejection(code="unsupported_timing_claim")

    registry = Registry(tuple(tools), eligible=eligible)
    names = {t.name for t in registry.specs}
    run = Run[str](
        run_id=_digest(scope.recording_id, model.model_id)[:32],
        scope=scope,
        model=model,
        limits=LIMITS,
        registry=registry,
        planner=guidance,
        allow=lambda name, s: s == scope and name in names,
        verify=verify,
    )
    trace, finding = run.run()
    if not finding:
        raise ValueError(f"Unverified sensor review: {trace.reason}")
    return trace, finding

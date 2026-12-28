"""Evidence-bound triage of a reviewed publisher change. Run only the trusted numeric kernel."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from functools import cache
from hashlib import sha256

from nav2_triage.application.experiments.contracts import Engine, TimingInput
from nav2_triage.application.experiments.patch_regression import build_schedule
from nav2_triage.application.experiments.regression_case import RegressionCase
from nav2_triage.application.experiments.repair import adapter_inputs
from nav2_triage.application.experiments.runtime import Runner
from nav2_triage.application.stop_inquiry import digest
from nav2_triage.application.workbench.engineering import RecordedVersion
from nav2_triage.diagnostics.stamp_delta import Cue, Pair, classify, inspect_change
from nav2_triage.diagnostics.stop_evidence import assess
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.incident import Window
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

TESTS = ("recovery", "old_frames")
LIMITS = Limits(steps=7, tools=5, wall_ms=20000, model_ms=2000)


@dataclass(frozen=True)
class Review:
    identity: str
    cue: Cue
    recovery: tuple[Pair, ...]
    old_frames: tuple[Pair, ...]
    failures: int
    total: int
    anchors: tuple[str, ...]

    def tests(self, name: str) -> tuple[Pair, ...]:
        if name not in TESTS:
            raise ValueError("Unknown challenge")
        return self.recovery if name == "recovery" else self.old_frames


def prepare(case: RegressionCase, version: RecordedVersion, before: bytes, after: bytes) -> Review:
    """The caller first verifies the complete catalog, including original controls."""
    gate = version.gate
    request = gate.request
    schedule = build_schedule(case.spec.trial)
    if (
        case.case_id != request.case_id
        or request.schedule_sha256 != fingerprint(schedule)
        or sha256(before).hexdigest() != request.reference_sha256
        or sha256(after).hexdigest() != request.candidate.sha256
    ):
        raise ValueError("Unbound source or case")
    groups: dict[str, list[Pair]] = {k: [] for k in TESTS}
    anchors: list[str] = []
    for trial, check, row, adapter, travel in zip(
        schedule.trials,
        gate.checks,
        version.review.observations,
        adapter_inputs(schedule),
        version.receipt.displacement_mm,
        strict=True,
    ):
        if trial.arm == "original":
            arrival, acquired = map(int, adapter.stimulus.timing.scans[-1])
            limit = int(trial.timing.timeout_ns)
            if len(row.probes) != 2 or not row.command or row.command.linear_x_m_s <= 0:
                raise ValueError("Missing control evidence")
            for p in row.probes:
                tick, age = int(p.tick_ns), int(p.age_ns)
                evidence = dict(
                    command="blocked" if p.output.linear_x_m_s == 0 else "pass",
                    motion="still" if abs(travel) <= 0.0001 else "moving",
                    monitor="invalid"
                    if (p.monitor.action_type, p.monitor.polygon_name) == (1, "invalid source")
                    else "other",
                    scan="expired" if 0 <= tick - arrival <= limit < age else "other",
                    ingress="fresh_changed"
                    if 0 <= tick - acquired <= limit and tick - age != acquired
                    else "other",
                )
                if assess(evidence).decision != "stamp_changed":
                    raise ValueError("Original stamp-change incident not reproduced")
            anchors.append(row.recording_sha256)
            continue
        if trial.arm not in ("candidate", "delayed"):
            continue
        key = "recovery" if trial.arm == "candidate" else "old_frames"
        ticks = tuple(map(int, trial.probes_ns))
        observed = check.observed
        probes = row.probes
        if (
            observed.recording_sha256 != row.recording_sha256
            or len(probes) != 2
            or tuple(int(p.tick_ns) for p in probes) != ticks
            or probes[0].scan_ordinal != probes[1].scan_ordinal
            or observed.ages_ns != tuple(p.age_ns for p in probes)
        ):
            raise ValueError("Unmatched recording probes")
        arrival, stamp = map(int, adapter.stimulus.timing.scans[-1])
        limit = int(trial.timing.timeout_ns)
        if (
            tuple(str(t - stamp) for t in ticks) != check.reference.ages_ns
            or any((t - stamp > limit) != (key == "old_frames") for t in ticks)
            or any(t - arrival > limit for t in ticks)
        ):
            raise ValueError("Unmatched input controls")
        published = {int(p.tick_ns) - int(p.age_ns) for p in probes}
        if len(published) != 1:
            raise ValueError("Expected one published frame")
        stopped: list[bool] = []
        for p in probes:
            stop = (p.monitor.action_type, p.monitor.polygon_name, p.output.linear_x_m_s)
            if stop not in ((1, "invalid source", 0.0), (0, "", 0.2)):
                raise ValueError("Unmodeled monitor response")
            stopped.append(stop[0] == 1)
        groups[key].append(
            Pair(
                trial.case,
                limit,
                arrival,
                (ticks[0], ticks[1]),
                stamp,
                published.pop(),
                (stopped[0], stopped[1]),
                row.recording_sha256,
                check.reference.recording_sha256,
            )
        )
    return Review(
        fingerprint(gate),
        inspect_change(before, after),
        tuple(groups["recovery"]),
        tuple(groups["old_frames"]),
        sum(c.observed.status != "passed" for c in gate.checks),
        len(gate.checks),
        tuple(anchors),
    )


def experiment(pair: Pair, stamp: int, runner: Runner, engine: Engine) -> dict[str, str]:
    if not engine.sandbox:
        raise ValueError("Sandbox unavailable")
    # Freeze arrival, clock, timeout and probe instants. Only the last frame header varies.
    data = TimingInput(
        window=Window(start_ns=str(pair.ticks[0]), end_ns=str(pair.ticks[1] + 1)),
        timeout_ns=str(pair.limit_ns),
        tick_ms=10 if pair.ticks[1] - pair.ticks[0] == 10_000_000 else 20,
        scans=((str(pair.arrival_ns), str(stamp)),),
    )
    result = runner.execute(data, lambda: False, expected=engine)
    if (
        result is None
        or not result.matches(data)
        or result.ticks != 2
        or result.arrival_gap_ticks
        or result.stale_ticks != sum(pair.stale(stamp))
    ):
        raise ValueError("Unverified numeric replay")
    return dict(
        input_sha256=fingerprint(data),
        result_sha256=fingerprint(result),
        stale=str(result.stale_ticks),
    )


def investigate(review: Review, model: Model, runner: Runner) -> tuple[Trace, str]:
    if model.accounting != "offline_bytes":
        raise ValueError("Local comparison only")
    if len(review.anchors) != 2 or len(review.recovery) != 2 or len(review.old_frames) != 2:
        raise ValueError("Both cadences and control recordings required")
    pairs = review.recovery + review.old_frames
    engine = runner.engine()
    scope = Scope(
        recording_id=digest(
            "patch-inquiry/v1", review.identity, asdict(review), fingerprint(engine)
        ),
        start_ns=str(min(p.arrival_ns for p in pairs)),
        end_ns=str(max(p.ticks[1] for p in pairs) + 1),
    )
    checks: dict[str, Callable[[], Result]] = {}
    tools: list[Tool] = []

    def add(name: str, needs: tuple[str, ...], read: Callable[[], dict[str, str]]) -> None:
        @cache
        def result() -> Result:
            facts = read()
            return Result(
                status="ok",
                facts=tuple(Fact(name=k, value=v) for k, v in facts.items()),
                evidence_ids=(digest(scope.model_dump(), name, facts),),
            )

        checks[name] = result

        def handle(scope: Scope) -> Result:
            return result()

        tools.append(Tool(ToolSpec(name=name, requires=needs), handle))

    def observe(key: str) -> dict[str, str]:
        group = review.tests(key)
        facts = dict(effect=classify(group))
        for i, p in enumerate(group, 1):
            facts[f"recording_{i}"] = p.recording_sha256
            facts[f"input_age_{i}"] = str(p.ticks[0] - p.input_stamp)
            facts[f"output_age_{i}"] = str(p.ticks[0] - p.published_stamp)
            facts[f"timeout_{i}"] = str(p.limit_ns)
        return facts

    def isolate() -> dict[str, str]:
        changed = [p for p in pairs if p.effect in ("missed_stop", "false_stop")]
        facts = dict(engine=fingerprint(engine))
        for i, p in enumerate(changed, 1):
            for side, stamp in (("published", p.published_stamp), ("restored", p.input_stamp)):
                for k, v in experiment(p, stamp, runner, engine).items():
                    facts[f"{side}_{i}_{k}"] = v
        return facts

    add(
        "inspect_change",
        (),
        lambda: dict(
            anchor_1=review.anchors[0],
            anchor_2=review.anchors[1],
            priority=review.cue.priority,
            writes=str(len(review.cue.writes)),
            conditional=str(len(review.cue.conditional)),
        ),
    )
    add("recovery", ("inspect_change",), lambda: observe("recovery"))
    add("old_frames", ("inspect_change",), lambda: observe("old_frames"))
    add("isolate_stamp", TESTS, isolate)
    add("check_suite", TESTS, lambda: dict(failures=str(review.failures), total=str(review.total)))

    def eligible(name: str, prior: tuple[Receipt, ...]) -> bool:
        if any(r.tool == name for r in prior):
            return False
        return name != "isolate_stamp" or any(
            r.result.get("effect") in ("false_stop", "missed_stop") for r in prior
        )

    def verify(action: Final, receipts: tuple[Receipt, ...]) -> str | Rejection:
        effects = {classify(review.tests(k)) for k in TESTS}
        changed = effects & {"false_stop", "missed_stop"}
        required = {"inspect_change", *TESTS, "check_suite"}
        if changed:
            required.add("isolate_stamp")
        if {r.tool for r in receipts} != required or any(
            r.result != checks[r.tool]() for r in receipts
        ):
            return Rejection(code="incomplete_patch_review")
        if (
            review.total != 12
            or "inconclusive" in effects
            or len(changed) > 1
            or bool(changed) != bool(review.failures)
        ):
            if isinstance(action, Collect) and action.need == "review_conflict":
                return action.need
        elif isinstance(action, Submit) and action.verdict == next(
            iter(changed), "no_regression_observed"
        ):
            return action.verdict
        return Rejection(code="unsupported_patch_claim")

    trace, decision = Run[str](
        run_id=digest(scope.recording_id, model.model_id)[:32],
        scope=scope,
        model=model,
        registry=Registry(tuple(tools), eligible=eligible),
        limits=LIMITS,
        allow=lambda name, s: s == scope and name in checks,
        verify=verify,
    ).run()
    if not decision:
        raise ValueError(f"Patch review failed: {trace.reason}")
    return trace, decision

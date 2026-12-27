"""Evidence-only stop review. No bench arm, expected verdict or filesystem in model context."""

import hashlib
import json
from dataclasses import dataclass

from nav2_triage.diagnostics.stop_evidence import INPUT, SOURCES, Assessment, assess, prioritize
from nav2_triage.harness.events import Limits, Trace
from nav2_triage.harness.loop import Run
from nav2_triage.harness.policy import Registry, Tool
from nav2_triage.harness.protocol import (
    Candidate,
    Collect,
    Fact,
    Final,
    Guidance,
    Model,
    Option,
    Receipt,
    Rejection,
    Result,
    Scope,
    Submit,
    ToolSpec,
)

LIMITS = Limits(steps=7, tools=5, wall_ms=10000, model_ms=2000)
REASONS = dict(
    command="locate_boundary",
    motion="confirm_response",
    monitor="identify_protection",
    scan="compare_age_and_range",
    ingress="locate_stamp_change",
)


def digest(*parts: object) -> str:
    return hashlib.sha256(
        json.dumps(parts, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class Reading:
    source: str
    state: str
    origin_sha256: str
    details: tuple[tuple[str, str], ...]

    def __post_init__(self) -> None:
        if (
            self.source not in SOURCES
            or len(self.origin_sha256) != 64
            or any(c not in "0123456789abcdef" for c in self.origin_sha256)
        ):
            raise ValueError("Invalid source provenance")
        if len(dict(self.details)) != len(self.details) or "state" in dict(self.details):
            raise ValueError("Duplicate evidence field")

    def result(self, scope: Scope) -> Result:
        facts = (
            Fact(name="state", value=self.state),
            *(Fact(name=k, value=v) for k, v in self.details),
        )
        return Result(
            status="ok",
            facts=facts,
            evidence_ids=(
                digest(
                    scope.model_dump(), self.source, self.origin_sha256, self.state, self.details
                ),
            ),
        )


@dataclass(frozen=True, slots=True)
class Inquiry:
    start_ns: int
    end_ns: int
    readings: tuple[Reading, ...]

    def __post_init__(self) -> None:
        if not 0 <= self.start_ns < self.end_ns or len({r.source for r in self.readings}) != len(
            self.readings
        ):
            raise ValueError("Invalid interval or duplicate source")

    @property
    def scope(self) -> Scope:
        key = digest(
            "stop/v1",
            self.start_ns,
            self.end_ns,
            sorted((r.source, r.origin_sha256, r.state, r.details) for r in self.readings),
        )
        return Scope(recording_id=key, start_ns=str(self.start_ns), end_ns=str(self.end_ns))


def guidance(
    offered: tuple[ToolSpec, ...], prior: tuple[Receipt, ...], tools_left: int, steps_left: int
) -> Guidance:
    observed = {r.tool: r.result.get("state") or "unknown" for r in prior}
    state = assess(observed)
    fresh = {spec.name: spec for spec in offered if spec.name not in observed}
    choices = prioritize(state, set(fresh))
    # Check the response before requesting upstream instrumentation.
    order = (
        "command",
        "motion",
        *(k for k in choices if k not in ("command", "motion", INPUT)),
        INPUT,
    )
    choices = tuple(k for k in order if k in choices)
    refs = tuple(range(1, len(prior) + 1))
    options = (
        tuple(Option(tool=k, reason=REASONS[k], timeout_ms=fresh[k].timeout_ms) for k in choices)
        if tools_left and steps_left > 1
        else ()
    )
    candidates = tuple(
        Candidate(
            name=name,
            status="unresolved" if state.required else "supported",
            signal="missing_source" if state.required else "corroborated",
            references=refs,
        )
        for name in state.remaining
    )
    return Guidance(
        policy="stop_evidence_v1",
        tools_left=tools_left,
        steps_left=steps_left,
        options=options,
        candidates=candidates,
    )


def investigate(case: Inquiry, model: Model) -> tuple[Trace, Assessment]:
    if model.accounting != "offline_bytes":
        raise ValueError("Local planning only")
    scope = case.scope
    catalogue = {r.source: r for r in case.readings}

    def eligible(name: str, prior: tuple[Receipt, ...]) -> bool:
        observed = {r.tool: r.result.get("state") for r in prior}
        if name in observed:
            return False
        return name != INPUT or observed.get("scan") == "expired"

    def verify(action: Final, receipts: tuple[Receipt, ...]) -> Assessment | Rejection:
        observed = {r.tool: catalogue[r.tool].state for r in receipts}
        if any(r.result != catalogue[r.tool].result(scope) for r in receipts):
            return Rejection(code="inconsistent_evidence")
        state = assess(observed)
        if any(k in catalogue for k in state.required):
            return Rejection(code="available_evidence_skipped")
        if state.conflicts or state.required:
            if isinstance(action, Collect) and action.need == state.decision:
                return state
        elif isinstance(action, Submit) and action.verdict == state.decision:
            return state
        return Rejection(code="unsupported_stop_claim")

    registry = Registry(
        tuple(Tool(ToolSpec(name=k), catalogue[k].result) for k in SOURCES if k in catalogue),
        eligible=eligible,
    )
    trace, decision = Run[Assessment](
        run_id=digest(scope.recording_id, model.model_id)[:32],
        scope=scope,
        registry=registry,
        model=model,
        limits=LIMITS,
        planner=guidance,
        allow=lambda name, s: name in catalogue and s == scope,
        verify=verify,
    ).run()
    if decision is None:
        raise ValueError(f"Stop inquiry rejected: {trace.reason}")
    return trace, decision

"""Host-owned source review. No planner can choose a repository, edit or protection setting."""

from pathlib import Path
from typing import Literal, Self

from pydantic import model_validator

from nav2_triage.application.launch_trace import LaunchTrace
from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import ProjectReader
from nav2_triage.application.repair_advice import RepairAdvice
from nav2_triage.application.source_index import SourceIndex, StampSite, build_index
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest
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

type PlanningModel = Model
_LIMITS = Limits(steps=4, tools=3, wall_ms=10000, context_bytes=4096, output_tokens=1536)
_TOOLS = (
    ToolSpec(name="check_stamp_event"),
    ToolSpec(name="find_scan_publisher", requires=("check_stamp_event",)),
    ToolSpec(name="trace_stamp_assignment", requires=("find_scan_publisher",)),
)


def _launch(advice: RepairAdvice) -> LaunchTrace:
    return advice.basis if isinstance(advice.basis, LaunchTrace) else advice.basis.trace


class ReviewTarget(Contract):
    site: StampSite
    monitor_id: Digest
    scan_id: Digest
    risk: Literal["timestamp_semantics"] = "timestamp_semantics"
    prerequisite: Literal["confirm_input_acquisition_clock"] = "confirm_input_acquisition_clock"
    operation: Literal["preserve_acquisition_stamp"] = "preserve_acquisition_stamp"
    rollback: Literal["discard_isolated_change"] = "discard_isolated_change"


class _Binding(Contract):
    advice_sha256: Digest
    index_sha256: Digest


def _scope(advice: RepairAdvice, index: SourceIndex) -> Scope:
    check = advice.event_check
    if not check:
        raise ValueError("Missing event")
    binding = _Binding(advice_sha256=fingerprint(advice), index_sha256=fingerprint(index))
    return Scope(
        recording_id=fingerprint(binding),
        start_ns=check.frames[0].arrival_ns,
        end_ns=check.event_ns,
    )


def _facts(**values: str | int) -> tuple[Fact, ...]:
    return tuple(Fact(name=k, value=str(v)) for k, v in values.items())


def _results(advice: RepairAdvice, index: SourceIndex) -> tuple[Result, ...]:
    check = advice.event_check
    proposal = advice.proposal
    if (
        not check
        or not proposal
        or index.topic != proposal.target_topic
        or index.commit != _launch(advice).inputs.commit
    ):
        raise ValueError("Source and incident must share a topic and pinned commit")
    event = Result(
        status="ok",
        evidence_ids=(check.monitor_id, check.frames[-1].evidence_id),
        facts=_facts(
            repeated=check.same_stamp_count,
            age_ns=check.age_ns,
            keep_timeout_ns=proposal.keep_timeout_ns,
        ),
    )
    unique = index.matching_publishers == 1 and not index.unresolved_declarations
    lookup = Result(
        status="ok" if unique else "partial",
        evidence_ids=(fingerprint(index),),
        facts=_facts(
            matches=index.matching_publishers,
            unresolved=index.unresolved_declarations,
            finding="unique" if unique else index.finding,
        ),
    )
    if not unique:
        return event, lookup
    site = index.site
    flow = Result(
        status="ok" if site else "partial",
        evidence_ids=(fingerprint(site),) if site else (),
        facts=_facts(
            finding=index.finding, stamp_line=site.stamp_line, publish_line=site.publish_line
        )
        if site
        else _facts(finding=index.finding),
    )
    return event, lookup, flow


def _verify(
    advice: RepairAdvice, index: SourceIndex, action: Final, receipts: tuple[Receipt, ...]
) -> ReviewTarget | Rejection | Literal["collect"]:
    expected = _results(advice, index)
    if (
        tuple(r.tool for r in receipts) != tuple(t.name for t in _TOOLS[: len(expected)])
        or tuple(r.result for r in receipts) != expected
    ):
        return Rejection(code="source_evidence_required")
    if isinstance(action, Collect) and not index.site and action.need == index.finding:
        return "collect"
    if (
        not isinstance(action, Submit)
        or not index.site
        or not advice.proposal
        or action.verdict != advice.proposal.action
        or not advice.event_check
    ):
        return Rejection(code="source_scope_denied")
    return ReviewTarget(
        site=index.site,
        monitor_id=advice.event_check.monitor_id,
        scan_id=advice.event_check.frames[-1].evidence_id,
    )


class RepairPlan(Contract):
    schema_version: Literal["repair-plan/v1"] = "repair-plan/v1"
    scope: Literal["review_only"] = "review_only"
    status: Literal["advice_gate", "request_source", "review_target", "planner_failed"]
    advice: RepairAdvice
    index: SourceIndex | None
    trace: Trace | None
    target: ReviewTarget | None

    @property
    def launch(self) -> LaunchTrace:
        return _launch(self.advice)

    @model_validator(mode="after")
    def check_plan(self) -> Self:
        if not self.advice.proposal:
            if self.status != "advice_gate" or self.index or self.trace or self.target:
                raise ValueError("Advice did not authorize planning")
            return self
        run = self.trace
        if (
            not run
            or not self.index
            or run.run_id != _launch(self.advice).parameters.run_id
            or run.cache_scope is not None
            or run.scope != _scope(self.advice, self.index)
            or run.tools != _TOOLS
            or run.limits != _LIMITS
            or run.accounting != "offline_bytes"
        ):
            raise ValueError("Unexpected planning scope")
        if not run.accepted:
            if self.target or self.status != "planner_failed":
                raise ValueError("Unverified plan")
            return self
        verified = _verify(self.advice, self.index, run.accepted, run.receipts)
        if isinstance(verified, Rejection):
            raise ValueError("Unsupported target")
        if verified == "collect":
            if self.target or self.status != "request_source":
                raise ValueError("Missing source evidence")
        elif self.status != "review_target" or self.target != verified:
            raise ValueError("Target differs from verified evidence")
        return self


def plan_repair(
    advice: RepairAdvice,
    repository: Path,
    project: ProjectReader,
    paths: tuple[str, ...],
    model: PlanningModel | None,
) -> RepairPlan:
    if not advice.proposal:
        return RepairPlan(status="advice_gate", advice=advice, index=None, trace=None, target=None)
    if not model or model.accounting != "offline_bytes":
        raise InputError("offline_planner", "A local source planner is required")
    launch = _launch(advice)
    index = build_index(
        repository, project, launch.inputs.commit, paths, advice.proposal.target_topic
    )
    scope = _scope(advice, index)
    results = _results(advice, index)

    def eligible(name: str, prior: tuple[Receipt, ...]) -> bool:
        return len(prior) < len(results) and name == _TOOLS[len(prior)].name

    def tool(i: int, spec: ToolSpec) -> Tool:
        return Tool(spec, lambda scope: results[i])

    run = Run[ReviewTarget | Literal["collect"]](
        run_id=launch.parameters.run_id,
        scope=scope,
        model=model,
        limits=_LIMITS,
        registry=Registry(tuple(tool(i, s) for i, s in enumerate(_TOOLS)), eligible=eligible),
        allow=lambda name, requested: requested == scope and any(s.name == name for s in _TOOLS),
        verify=lambda action, receipts: _verify(advice, index, action, receipts),
    )
    trace, decision = run.run()
    target = decision if isinstance(decision, ReviewTarget) else None
    return RepairPlan(
        status="review_target"
        if target
        else "request_source"
        if decision == "collect"
        else "planner_failed",
        advice=advice,
        index=index,
        trace=trace,
        target=target,
    )

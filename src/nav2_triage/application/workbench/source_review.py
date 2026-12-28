"""Read-only case projection. Only a verified repair target can enter patch preparation."""

from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator

from nav2_triage.application.experiments.stamp_check import StampCheck
from nav2_triage.application.launch_trace import LaunchContext
from nav2_triage.application.monitor_readback import (
    Match,
    MonitorReadback,
    RuntimeReview,
    Timing,
    review_sample,
)
from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import ProjectReader
from nav2_triage.application.publisher_flow import Hop, inspect_module, project_modules
from nav2_triage.application.repair_advice import Need, advise
from nav2_triage.application.repair_plan import PlanningModel, RepairPlan, plan_repair
from nav2_triage.application.source_index import StampSite
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest


class BoundSample(Contract):
    input_sha256: Digest
    sample: MonitorReadback
    same_clock: bool = False


class Modules(Contract):
    root: str
    names: tuple[str, ...] = Field(min_length=1, max_length=8)


class InquirySettings(Contract):
    readback: BoundSample | None = None
    modules: Modules | None = None
    demo_comparison: MonitorReadback | None = None

    @model_validator(mode="after")
    def exclusive(self) -> Self:
        if self.readback and self.demo_comparison:
            raise ValueError("Comparison and active sample must be separate")
        return self


class SourceResult(Contract):
    scope: Literal["static_only"] = "static_only"
    recording_sha256: Digest
    input_sha256: Digest
    commit: str
    launch: str
    launch_sha256: Digest
    node: str
    observed_commit: str | None
    sample_sha256: Digest | None
    commit_match: Match
    version_match: Match
    timing: Timing | None
    drift: tuple[str, ...]
    event: StampCheck | None
    topic: str | None
    needs: tuple[Need, ...]
    site: StampSite | None
    path: tuple[Hop, ...]
    tools: tuple[str, ...]
    next_check: Literal[
        "confirm_deployment",
        "pair_input_output",
        "inspect_upstream",
        "check_protection",
        "collect_evidence",
        "resolve_source",
        "no_change",
    ]


class SourceReview(Contract):
    primary: SourceResult
    comparison: SourceResult | None = None


def follow(modules: Modules, plan: RepairPlan, git: ProjectReader, repo: Path) -> tuple[Hop, ...]:
    index = plan.index
    if not index or index.finding != "unresolved_flow" or not plan.trace or not plan.trace.accepted:
        return ()
    paths = project_modules(modules.root, modules.names)
    files = {f.path: f.sha256 for f in index.files}
    if not set(paths.values()) <= files.keys():
        raise InputError("source_selection", "Modules outside configured sources")
    chain: list[Hop] = []
    name, symbol = modules.names[0], ""
    for _ in range(3):
        hop = inspect_module(
            git,
            repo,
            index.commit,
            paths,
            index.topic,
            name,
            symbol,
            tuple(h.module for h in chain),
        )
        if hop.sha256 != files[hop.file]:
            raise InputError("source_snapshot", "Indexed module changed")
        chain.append(hop)
        if hop.finding != "follow" or not hop.next_module or not hop.next_symbol:
            break
        name, symbol = hop.next_module, hop.next_symbol
    return tuple(chain)


def summarize(plan: RepairPlan, path: tuple[Hop, ...]) -> SourceResult:
    advice = plan.advice
    live = advice.basis if isinstance(advice.basis, RuntimeReview) else None
    trace = plan.launch
    commit = live.commit_declaration if live else "unknown"
    version = live.version_declaration if live else "unknown"
    site = plan.target.site if plan.target else None
    action: Literal[
        "confirm_deployment",
        "pair_input_output",
        "inspect_upstream",
        "check_protection",
        "collect_evidence",
        "resolve_source",
        "no_change",
    ]
    if commit == "conflict" or version == "conflict":
        action = "confirm_deployment"
    elif advice.status == "hold_protection":
        action = "check_protection"
    elif advice.status == "no_change":
        action = "no_change"
    elif site or (path and path[-1].finding == "frame_cache"):
        action = "pair_input_output"
    elif path and path[-1].finding == "passthrough":
        action = "inspect_upstream"
    elif advice.proposal:
        action = "resolve_source"
    else:
        action = "collect_evidence"
    return SourceResult(
        recording_sha256=trace.parameters.recording_sha256,
        input_sha256=trace.parameters.baseline.input_sha256,
        commit=trace.inputs.commit,
        launch=trace.inputs.launch,
        launch_sha256=trace.inputs.launch_sha256,
        node=trace.inputs.node,
        observed_commit=live.sample.deployment_commit if live else None,
        sample_sha256=live.sample_sha256 if live else None,
        commit_match=commit,
        version_match=version,
        timing=live.timing if live else None,
        drift=tuple(r.field for r in live.rows if r.status != "same") if live else (),
        event=advice.event_check,
        topic=advice.proposal.target_topic if advice.proposal else None,
        needs=advice.needs,
        site=site,
        path=path,
        tools=tuple(r.tool for r in plan.trace.receipts) if plan.trace else (),
        next_check=action,
    )


def investigate_source(
    context: LaunchContext,
    settings: InquirySettings,
    repository: Path,
    git: ProjectReader,
    sources: tuple[str, ...],
    planner: PlanningModel,
) -> tuple[RepairPlan, SourceReview]:
    bound = settings.readback
    if bound and bound.input_sha256 != context.evidence.input_sha256:
        raise InputError("readback_binding", "Readback is bound to another case input")

    def inspect(sample: MonitorReadback | None, shared: bool) -> tuple[RepairPlan, SourceResult]:
        live = review_sample(context, sample, same_clock=shared) if sample else None
        plan = plan_repair(advise(context, live), repository, git, sources, planner)
        path = follow(settings.modules, plan, git, repository) if settings.modules else ()
        return plan, summarize(plan, path)

    plan, result = inspect(bound.sample if bound else None, bound.same_clock if bound else False)
    comparison = None
    if settings.demo_comparison:
        _, comparison = inspect(settings.demo_comparison, False)
    return plan, SourceReview(primary=result, comparison=comparison)

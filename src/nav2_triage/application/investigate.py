"""Application boundary. A fresh preflight and an isolated runtime per invocation."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter_ns
from typing import Literal, Self

from pydantic import model_validator

from nav2_triage.application.planning import EvidencePlanner, validate_guidance
from nav2_triage.application.ports import RecordingReader
from nav2_triage.application.preflight import preflight
from nav2_triage.application.tools import Checks, cache_scope, recording_id, snapshot_scope
from nav2_triage.application.verify import Review, references_match
from nav2_triage.domain.evidence import Digest, Preflight
from nav2_triage.domain.incident import Contract
from nav2_triage.domain.verdict import Decision, Rules
from nav2_triage.harness.events import Journal, Limits, Trace
from nav2_triage.harness.loop import Run
from nav2_triage.harness.policy import Authorize
from nav2_triage.harness.protocol import Cancelled, Clock, Collect, Model


class Investigation(Contract):
    schema_version: Literal["1"] = "1"
    incident_id: str
    input_sha256: Digest
    recording_sha256: Digest
    rules: Rules
    trace: Trace
    decision: Decision | None

    @model_validator(mode="after")
    def check_publication(self) -> Self:
        validate_guidance(self.trace)
        if (
            self.trace.cache_scope
            and self.trace.cache_scope.rules_sha256 != cache_scope(self.rules).rules_sha256
        ):
            raise ValueError("Cache scope does not match rules")
        if self.trace.scope.recording_id != recording_id(self.trace.run_id, self.input_sha256):
            raise ValueError("Run and input scope mismatch")
        proposal = self.trace.accepted
        if (self.decision is None) != (proposal is None):
            raise ValueError("Decision must match the terminal state")
        if proposal and self.decision:
            verdict = "inconclusive" if isinstance(proposal, Collect) else proposal.verdict
            if self.decision.verdict != verdict:
                raise ValueError("Published category differs from verified proposal")
        return self


@dataclass(frozen=True, slots=True)
class Investigator:
    reader: RecordingReader
    model: Model

    def investigate(
        self,
        path: Path,
        *,
        limits: Limits | None = None,
        allow: Authorize | None = None,
        clock: Clock = perf_counter_ns,
        cancelled: Cancelled = lambda: False,
        run_id: str | None = None,
    ) -> Investigation:
        report = preflight(path, self.reader, run_id=run_id)
        return self.run_snapshot(
            report, limits=limits, allow=allow, clock=clock, cancelled=cancelled
        )

    def run_snapshot(
        self,
        report: Preflight,
        *,
        limits: Limits | None = None,
        allow: Authorize | None = None,
        clock: Clock = perf_counter_ns,
        cancelled: Cancelled = lambda: False,
        checkpoint: Journal | None = None,
        persist: Callable[[Journal], None] | None = None,
    ) -> Investigation:
        scope = snapshot_scope(report)
        rules = Rules()
        registry = Checks(report, rules).registry()
        guided = bool(report.deployment and (report.deployment.investigation or report.parameters))
        if checkpoint:
            if not references_match(report, checkpoint.receipts):
                raise ValueError("Checkpoint references foreign evidence")
            validate_guidance(checkpoint)
            # A legacy open run keeps its original context protocol until terminal.
            requests = [e for e in checkpoint.events if e.kind == "request"]
            if requests:
                guided = requests[0].guidance is not None
        permitted = frozenset(s.name for s in registry.specs)

        def authorize(name: str, target: object) -> bool:
            return name in permitted and target == scope and (allow is None or allow(name, scope))

        run = Run[Decision](
            run_id=report.run_id,
            cache_scope=cache_scope(rules) if not checkpoint or checkpoint.cache_scope else None,
            scope=scope,
            registry=registry,
            model=self.model,
            verify=Review(report),
            planner=EvidencePlanner(registry.specs) if guided else None,
            allow=authorize,
            limits=limits or (checkpoint.limits if checkpoint else Limits()),
            clock=clock,
            cancelled=cancelled,
            persist=persist,
        )
        trace, decision = run.run(checkpoint)
        return Investigation(
            incident_id=report.incident_id,
            input_sha256=report.input_sha256,
            recording_sha256=report.recording_sha256,
            rules=rules,
            trace=trace,
            decision=decision,
        )


__all__ = ["Investigation", "Investigator", "Limits"]

"""Bind the operator's experiment actions to one workbench case and investigation."""

from typing import Literal

from nav2_triage.application.experiments.comparison import TimingComparison
from nav2_triage.application.experiments.contracts import (
    Experiment,
    ExperimentRequest,
    Frozen,
    Plan,
)
from nav2_triage.application.experiments.feedback import HypothesisReview
from nav2_triage.application.experiments.navigation import MissionPlan, propose
from nav2_triage.application.experiments.patterns import TimingPatterns
from nav2_triage.application.experiments.prepare import prepare
from nav2_triage.application.experiments.review import ExperimentReview, review, review_panel
from nav2_triage.application.experiments.runtime import Experiments
from nav2_triage.application.ports import InputError
from nav2_triage.application.workbench.contracts import Contract, Digest
from nav2_triage.application.workbench.jobs import Runtime

Tick = Literal[10, 20, 50]
Operation = Literal["run", "resume", "cancel", "recover"]


class Approval(Contract):
    tick_ms: Tick
    plan_sha256: Digest


class Proposal(Contract):
    plan: Plan
    review: ExperimentReview


class ExperimentHistory(Contract):
    experiments: tuple[Experiment, ...]


class ExperimentPanel(Contract):
    experiment: Experiment
    review: ExperimentReview
    comparison: TimingComparison | None
    patterns: TimingPatterns | None
    feedback: HypothesisReview | None
    navigation: MissionPlan | None


class ExperimentDesk:
    def __init__(self, runtime: Runtime, jobs: Experiments):
        self.runtime = runtime
        self.jobs = jobs

    def freeze(self, cid: str, rid: str, version: int, tick: Tick) -> Frozen:
        request = ExperimentRequest(
            schema_version="experiment-request/v1",
            template="scan_freshness/v1",
            case_id=cid,
            run_id=rid,
            version=version,
            tick_ms=tick,
        )
        return prepare(
            request, self.runtime.bench, self.runtime.archive(None), self.jobs.runner.engine()
        )

    def preview(self, cid: str, rid: str, version: int, tick: Tick) -> Proposal:
        frozen = self.freeze(cid, rid, version, tick)
        return Proposal(plan=frozen.plan, review=review(frozen))

    def approve(self, cid: str, rid: str, version: int, approval: Approval, key: str) -> Experiment:
        frozen = self.freeze(cid, rid, version, approval.tick_ms)
        return self.jobs.submit(key, frozen, expected_plan=approval.plan_sha256)

    def _linked(self, cid: str, rid: str) -> None:
        case = self.runtime.bench.repository.get(cid)
        if not any(link.run_id == rid for rev in case.revisions for link in rev.runs):
            raise InputError("unknown_link", "Unknown investigation for this case")

    def history(self, cid: str, rid: str) -> ExperimentHistory:
        self._linked(cid, rid)
        return ExperimentHistory(experiments=self.jobs.ledger.recent(cid, rid))

    def read(self, cid: str, rid: str, identity: str) -> tuple[Experiment, Frozen]:
        self._linked(cid, rid)
        job, data = self.jobs.ledger.read(identity)
        request = job.plan.request
        if request.case_id != cid or request.run_id != rid:
            raise InputError("unknown_experiment", "Experiment not found")
        return job, data

    def panel(self, cid: str, rid: str, identity: str) -> ExperimentPanel:
        job, data = self.read(cid, rid, identity)
        snapshot, analysis = review_panel(data, job)
        return ExperimentPanel(
            experiment=job,
            review=snapshot,
            comparison=analysis.comparison if analysis else None,
            patterns=analysis.profile if analysis else None,
            feedback=analysis.feedback if analysis else None,
            navigation=propose(analysis.feedback) if analysis else None,
        )

    def act(
        self, cid: str, rid: str, identity: str, operation: Operation, sequence: int, digest: str
    ) -> Experiment:
        job, _ = self.read(cid, rid, identity)
        if job.plan_sha256 != digest:
            raise InputError("plan_changed", "Check the approved plan")
        # Each state-changing action atomically consumes one observed event sequence.
        if operation == "cancel":
            return self.jobs.cancel(identity, expected=sequence)
        if operation == "recover":
            return self.jobs.recover(identity, expected=sequence)
        return self.jobs.run(identity, resume=operation == "resume", expected=sequence)

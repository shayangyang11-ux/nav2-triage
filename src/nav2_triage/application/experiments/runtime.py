"""One owner per ledger. No automatic retry after losing an execution owner."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Protocol
from uuid import uuid4

from nav2_triage.application.experiments.contracts import (
    MAX_ATTEMPTS,
    Engine,
    Experiment,
    Frozen,
    Problem,
    Status,
    TimingInput,
    TimingResult,
    Transition,
)
from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError
from nav2_triage.domain.collector import fingerprint


class Ledger(Protocol):
    def recent(self, case_id: str, run_id: str) -> tuple[Experiment, ...]: ...
    def pending(self) -> tuple[Experiment, ...]: ...
    def admit(self, key: str, data: Frozen, job: Experiment) -> Experiment: ...
    def owner(self) -> AbstractContextManager[None]: ...
    def read(self, identity: str) -> tuple[Experiment, Frozen]: ...
    def change(self, identity: str, update: Callable[[Experiment], Experiment]) -> Experiment: ...


class Runner(Protocol):
    def engine(self) -> Engine: ...
    def execute(
        self, data: TimingInput, cancelled: Callable[[], bool], *, expected: Engine | None = None
    ) -> TimingResult | None: ...


class WorkerFailure(Exception):
    def __init__(self, code: Problem):
        self.code: Problem = code
        super().__init__(code)


def _event(status: Status, issue: Problem | None = None) -> Transition:
    return Transition(status=status, utc=datetime.now(UTC).isoformat(), issue=issue)


def _move(
    job: Experiment,
    status: Status,
    issue: Problem | None = None,
    result: TimingResult | None = None,
) -> Experiment:
    return Experiment(
        experiment_id=job.experiment_id,
        plan=job.plan,
        plan_sha256=job.plan_sha256,
        status=status,
        attempts=job.attempts + int(status == "running"),
        events=(*job.events, _event(status, issue)),
        result=result,
    )


Operation = Literal["run", "resume", "cancel", "recover"]


def available_operations(job: Experiment) -> tuple[Operation, ...]:
    """Actions for this receipt. Recovery still needs the exclusive owner lock."""
    if job.status == "queued":
        return ("run", "cancel")
    if job.status == "interrupted":
        return ("resume", "cancel") if job.attempts < MAX_ATTEMPTS else ("cancel",)
    if job.status == "running":
        return ("recover", "cancel")
    if job.status == "cancelling":
        return ("recover",)
    return ()


def _check_observation(job: Experiment, expected: int | None, digest: str | None) -> None:
    # Both values are checked against the row held by ledger.change, not an earlier read.
    if digest is not None and job.plan_sha256 != digest:
        raise InputError("plan_changed", "Check the approved plan")
    if expected is not None and len(job.events) != expected:
        raise InputError("stale_experiment", "Experiment status changed. Refresh before acting")


class Experiments:
    def __init__(self, ledger: Ledger, runner: Runner):
        self.ledger = ledger
        self.runner = runner

    def submit(self, key: str, data: Frozen, *, expected_plan: str | None = None) -> Experiment:
        digest = fingerprint(data.plan)
        if expected_plan is not None and digest != expected_plan:
            raise InputError("plan_changed", "Preview the current plan before submitting")
        job = Experiment(
            experiment_id=uuid4().hex,
            plan=data.plan,
            plan_sha256=digest,
            status="queued",
            attempts=0,
            events=(_event("queued"),),
        )
        return self.ledger.admit(key, data, job)

    def status(self, identity: str) -> Experiment:
        return self.ledger.read(identity)[0]

    def act(
        self, identity: str, operation: Operation, *, sequence: int | None, digest: str | None
    ) -> Experiment:
        """HTTP always pins both fields. Local CLI scripts can opt in as a pair."""
        if (sequence is None) != (digest is None):
            raise InputError("usage", "Supply both the observed event count and plan SHA256")
        if operation == "cancel":
            return self.cancel(identity, expected=sequence, digest=digest)
        if operation == "recover":
            return self.recover(identity, expected=sequence, digest=digest)
        if operation not in ("run", "resume"):
            raise InputError("invalid_operation", "Unknown experiment operation")
        return self.run(identity, resume=operation == "resume", expected=sequence, digest=digest)

    def cancel(
        self, identity: str, *, expected: int | None = None, digest: str | None = None
    ) -> Experiment:
        def update(job: Experiment) -> Experiment:
            _check_observation(job, expected, digest)
            if "cancel" not in available_operations(job):
                return job
            return _move(job, "cancelling" if job.status == "running" else "cancelled")

        return self.ledger.change(identity, update)

    def recover(
        self, identity: str, *, expected: int | None = None, digest: str | None = None
    ) -> Experiment:
        def reconcile(job: Experiment) -> Experiment:
            _check_observation(job, expected, digest)
            if "recover" not in available_operations(job):
                return job
            if job.status == "cancelling":
                return _move(job, "cancelled")
            return _move(job, "interrupted", "owner_lost")

        with self.ledger.owner():
            return self.ledger.change(identity, reconcile)

    def run(
        self,
        identity: str,
        *,
        resume: bool = False,
        expected: int | None = None,
        digest: str | None = None,
    ) -> Experiment:
        def claim(job: Experiment) -> Experiment:
            _check_observation(job, expected, digest)
            actions = available_operations(job)
            if not actions:
                return job
            if "recover" in actions:
                raise InputError("recovery_required", "Recover the interrupted execution first")
            if job.status == "interrupted" and not resume:
                raise InputError("resume_required", "Explicit resume required for this experiment")
            if job.status == "queued" and resume:
                raise InputError("not_interrupted", "Use run for queued experiments")
            if resume and "resume" not in actions:
                raise InputError("attempt_limit", "No remaining execution attempts")
            try:
                current_engine = self.runner.engine()
            except (OSError, StoreError):
                return _move(job, "failed", "sandbox_unavailable")
            if job.plan.engine != current_engine:
                return _move(job, "failed", "engine_changed")
            if not current_engine.sandbox:
                return _move(job, "failed", "sandbox_unavailable")
            return _move(job, "running")

        with self.ledger.owner():
            job = self.ledger.change(identity, claim)
            if job.status != "running":
                return job
            _, data = self.ledger.read(identity)

            def cancelled() -> bool:
                return self.status(identity).status == "cancelling"

            result = None
            problem: Problem | None = None
            try:
                result = self.runner.execute(data.timing, cancelled, expected=job.plan.engine)
                if result is None or not result.matches(data.timing):
                    problem = "invalid_output"
            except WorkerFailure as exc:
                problem = exc.code
            except OSError:
                problem = "worker_error"
            except KeyboardInterrupt:
                problem = "operator_interrupt"

            def finish(current: Experiment) -> Experiment:
                # Cancellation committed before publication wins, even on a successful exit.
                if current.status == "cancelling":
                    return _move(current, "cancelled")
                if problem == "operator_interrupt":
                    return _move(current, "interrupted", problem)
                if problem == "deadline":
                    return _move(current, "timed_out", problem)
                if problem:
                    return _move(current, "failed", problem)
                return _move(current, "completed", result=result)

            return self.ledger.change(identity, finish)


@dataclass(frozen=True)
class ExperimentHost:
    ledger: Callable[[Path], Ledger]
    runner: Runner

    def __call__(self, path: Path) -> Experiments:
        return Experiments(self.ledger(path), self.runner)

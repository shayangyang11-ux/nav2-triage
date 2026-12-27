"""One serial worker per workspace. Only explicit, digest-bound approvals can enqueue."""

from collections.abc import Generator
from contextlib import contextmanager
from threading import Event, Lock, Thread
from typing import Protocol

from nav2_triage.application.experiments.campaign import (
    MAX_ATTEMPTS,
    Action,
    Campaign,
    PairPlan,
    Round,
    State,
    interpret,
    select_pair,
)
from nav2_triage.application.experiments.guidance import Planner, PlanningDecision, decide, observe
from nav2_triage.application.experiments.navigation import Trace
from nav2_triage.application.ports import InputError
from nav2_triage.domain.collector import fingerprint


class Ledger(Protocol):
    def initialize(self) -> None: ...
    def read(self, identity: str) -> Campaign | None: ...
    def active(self) -> list[Campaign]: ...
    def append(self, job: Campaign) -> None: ...


class NavigationRunner(Protocol):
    def digest(self) -> str: ...
    def execute(self, job: Campaign, stop: Event) -> Round: ...
    def verify(self, job: Campaign, index: int) -> Trace: ...


class Dispatcher:
    def __init__(self, ledger: Ledger, runner: NavigationRunner, planner: Planner | None = None):
        self.planner = planner
        self.ledger = ledger
        self.runner = runner
        self.lock = Lock()
        self.wake = Event()
        self.stop = Event()
        self.interrupt = Event()
        self.thread: Thread | None = None

    def _save(
        self,
        job: Campaign,
        state: State,
        *,
        issue: str | None = None,
        start: bool = False,
        result: Round | None = None,
        decision: PlanningDecision | None = None,
    ) -> Campaign:
        attempts = list(job.attempts)
        if start:
            attempts[len(job.rounds)] += 1
        rounds = job.rounds if result is None else (*job.rounds, result)
        finding = (
            interpret(job.plan, rounds[0], rounds[1], job.thresholds())
            if len(rounds) == 2
            else None
        )
        updated = Campaign(
            plan=job.plan,
            plan_sha256=job.plan_sha256,
            sequence=job.sequence + 1,
            attempts=(attempts[0], attempts[1]),
            rounds=rounds,
            state=state,
            issue=issue,
            finding=finding,
            pending_microcny=(
                10240
                if state == "planning"
                and job.plan.advisor
                and job.plan.advisor.provider != "offline"
                else job.pending_microcny
                if state == "cancelling" or issue == "decision_unsettled"
                else 0
            ),
            decisions=job.decisions if decision is None else (*job.decisions, decision),
        )
        self.ledger.append(updated)
        return updated

    def _interrupted(self, job: Campaign, reason: str) -> Campaign:
        if job.state == "cancelling":
            return self._save(
                job, "cancelled", issue="decision_unsettled" if job.pending_microcny else None
            )
        if job.state == "planning":
            return self._save(job, "failed", issue="decision_unsettled")
        used = job.attempts[len(job.rounds)] if len(job.rounds) < 2 else 0
        return self._save(job, "failed" if used >= MAX_ATTEMPTS else "paused", issue=reason)

    @contextmanager
    def serve(self) -> Generator[None]:
        self.ledger.initialize()
        for job in self.ledger.active():
            if job.state != "paused":
                self._interrupted(job, "owner_lost")
        self.stop.clear()
        thread = self.thread = Thread(target=self._loop, name="nav2-simulation")
        thread.start()
        try:
            yield
        finally:
            with self.lock:
                self.stop.set()
                self.interrupt.set()
                self.wake.set()
            thread.join()

    def control(self, plan: PairPlan, operation: Action, digest: str, sequence: int) -> Campaign:
        with self.lock:
            if not self.thread or not self.thread.is_alive() or self.stop.is_set():
                raise InputError("unavailable", "Simulation worker unavailable")
            if digest != fingerprint(plan):
                raise InputError("plan_changed", "Check simulation plan")
            job = self.ledger.read(plan.basis.experiment_id)
            if job and job.plan != plan:
                raise InputError("plan_changed", "Plan changed")
            if operation in ("approve", "guide") and (operation == "guide") != (
                plan.advisor is not None
            ):
                raise InputError("plan_changed", "Wrong approval mode")
            if operation in ("approve", "guide", "resume"):
                advisor = self.planner.spec if plan.advisor and self.planner else None
                if plan != select_pair(plan.case_id, plan.basis, self.runner.digest(), advisor):
                    raise InputError("engine_changed", "Runner or strategy changed")
            if operation in ("approve", "guide"):
                if job:
                    return job
                if sequence != 0:
                    raise InputError("stale_experiment", "Approval must reference preview")
                if len(self.ledger.active()) >= 4:
                    raise InputError("queue_full", "Four active campaigns")
                job = Campaign(plan=plan, plan_sha256=digest, sequence=1, state="queued")
                self.ledger.append(job)
                self.wake.set()
                return job
            if not job or sequence != job.sequence:
                raise InputError("stale_experiment", "Refresh campaign")
            if operation == "resume" and job.state == "paused":
                updated = self._save(job, "queued")
                self.wake.set()
                return updated
            if operation == "cancel" and job.state == "planning":
                updated = self._save(job, "cancelling")
                self.interrupt.set()
                return updated
            if operation in ("pause", "cancel") and job.state == "running":
                updated = self._save(job, "pausing" if operation == "pause" else "cancelling")
                self.interrupt.set()
                return updated
            if operation == "pause" and job.state == "queued":
                return self._save(job, "paused")
            if operation == "cancel" and job.state in ("queued", "paused"):
                return self._save(job, "cancelled")
            raise InputError("stale_experiment", "Command not allowed in this state")

    def _verify(self, job: Campaign) -> None:
        if self.runner.digest() != job.plan.runner_sha256:
            raise InputError("engine_changed", "Runner changed")
        for i in range(len(job.rounds)):
            self.runner.verify(job, i)

    def _plan(self, job: Campaign) -> None:
        # The planning checkpoint is durable before the first outbound byte. A lost
        # response is terminal: never replay a potentially billed call on restart.
        decision = None
        issue = "planner_error"
        try:
            self._verify(job)
            if not self.planner or self.planner.spec != job.plan.advisor:
                raise InputError("engine_changed", "Planner changed")
            obs = observe(
                job.plan.basis,
                job.plan.thresholds_ms,
                job.decisions,
                tuple(r.receipt for r in job.rounds),
                job.finding.assessment if job.finding else None,
                bool(job.finding and job.finding.reason == "environment_changed"),
            )
            if not self.interrupt.is_set():
                decision = decide(self.planner, obs, job.decisions)
        except InputError as exc:
            issue = exc.code
        except Exception:
            issue = "planner_error"
        with self.lock:
            current = self.ledger.read(job.plan.basis.experiment_id)
            if not current:
                raise RuntimeError("Lost simulation approval")
            if self.interrupt.is_set():
                self._save(current, "cancelled", decision=decision, issue="operator_interrupt")
            elif decision is None or not decision.selection:
                self._save(
                    current,
                    "failed",
                    decision=decision,
                    issue=decision.issue if decision else issue,
                )
            elif len(job.rounds) == 2:
                self._save(current, "completed", decision=decision)
            elif decision.selection.choice in (
                "test_stamp",
                "test_delivery",
                "compare_default",
                "compare_alternate",
            ):
                self._save(current, "queued", decision=decision)
            else:
                self._save(current, "needs_evidence", decision=decision)

    def _loop(self) -> None:
        while not self.stop.is_set():
            self.wake.wait()
            while True:
                with self.lock:
                    if self.stop.is_set():
                        return
                    item = next((j for j in self.ledger.active() if j.state == "queued"), None)
                    if not item:
                        self.wake.clear()
                        break
                    self.interrupt.clear()
                    job = (
                        self._save(item, "planning")
                        if item.needs_decision()
                        else self._save(item, "running", start=True)
                    )
                if job.state == "planning":
                    self._plan(job)
                    continue
                result = None
                issue = "worker_error"
                try:
                    self._verify(job)
                    candidate = self.runner.execute(job, self.interrupt)
                    if job.rounds:
                        interpret(job.plan, job.rounds[0], candidate, job.thresholds())
                    result = candidate
                except InputError as exc:
                    issue = exc.code
                except Exception:
                    issue = "worker_error"
                with self.lock:
                    active = self.ledger.read(job.plan.basis.experiment_id)
                    if active is None:
                        raise RuntimeError("Lost campaign")
                    if self.interrupt.is_set():
                        self._interrupted(active, "operator_interrupt")
                    elif result is None:
                        self._interrupted(active, issue)
                    else:
                        self._save(
                            active,
                            "completed" if active.rounds and not active.plan.advisor else "queued",
                            result=result,
                        )

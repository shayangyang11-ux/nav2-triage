"""Offline job lifecycle and read models. HTTP clients never own the worker."""

import logging
from collections.abc import Callable, Generator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from threading import Event as Signal
from threading import Thread
from typing import Literal, Protocol

from pydantic import Field

from nav2_triage.application.experiments.dispatcher import Dispatcher
from nav2_triage.application.experiments.runtime import Experiments
from nav2_triage.application.history import Archive
from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError
from nav2_triage.application.workbench.cases import Workbench
from nav2_triage.domain.cases import Case, Review, RunId, Workflow
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.verdict import Decision
from nav2_triage.harness.events import Event, Limits, Metrics

Operation = Literal["start", "resume"]
type EventPage = tuple[tuple[Event, ...], Literal["open", "terminal", "interrupted"]]
JobStatus = Literal[
    "queued", "preflight", "running", "interrupted", "completed", "failed", "cancelled"
]
logger = logging.getLogger(__name__)


class Job(Contract):
    schema_version: Literal["job/v1"] = "job/v1"
    job_id: RunId
    case_id: RunId
    revision_id: RunId
    operation: Operation
    status: JobStatus
    run_id: RunId | None
    limits: Limits
    created_utc: str
    updated_utc: str
    error_code: str | None


class JobList(Contract):
    jobs: tuple[Job, ...]


class Detail(Contract):
    case: Case
    current_revision_id: RunId
    selected_run_id: RunId | None
    completed_runs: tuple[RunId, ...]
    workflow: Workflow
    latest_job: Job | None


class Snapshot(Contract):
    schema_version: Literal["run/v1"] = "run/v1"
    run_id: RunId
    case_id: RunId
    revision_id: RunId
    status: Literal["open", "completed", "failed", "cancelled"]
    seq: int
    limits: Limits
    metrics: Metrics
    events: tuple[Event, ...]
    decision: Decision | None


class Progress(Contract):
    schema_version: Literal["progress/v1"] = "progress/v1"
    run_id: RunId
    event: Event


class Start(Contract):
    limits: Limits = Field(default_factory=Limits)


class Dispatch(Contract):
    job: Job
    reserved_id: RunId


class Queue(Protocol):
    def owner(self, upgrade: bool) -> AbstractContextManager[None]: ...
    def admit(
        self, operation: Operation, target: str, version: int, key: str, limits: Limits | None
    ) -> Job: ...
    def get_job(self, job_id: str) -> Job: ...
    def recent_jobs(self, case_id: str | None, limit: int) -> JobList: ...
    def cancel_job(self, job_id: str, key: str) -> Job: ...
    def detail(self, case_id: str) -> Detail: ...
    def review(
        self, case_id: str, key: str, digest: str, entry: Review | None = None
    ) -> Review | None: ...
    def snapshot(self, run_id: str) -> Snapshot: ...
    def events(self, run_id: str, after: int) -> EventPage: ...
    def claim(self) -> Dispatch | None: ...
    def stop_job(self, job_id: str, code: str) -> None: ...


class Runtime:
    def __init__(
        self,
        queue: Queue,
        bench: Workbench,
        archive: Callable[[str | None], Archive],
        *,
        experiments: Experiments | None = None,
        navigation: Dispatcher | None = None,
    ) -> None:
        self.queue = queue
        self.bench = bench
        self.archive = archive
        self.experiments = experiments
        self.navigation = navigation
        self._wake = Signal()
        self._stop = Signal()
        self._thread: Thread | None = None

    @property
    def ready(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop.is_set()

    @contextmanager
    def serve(self, upgrade: bool = False) -> Generator[None]:
        with (
            self.queue.owner(upgrade),
            self.navigation.serve() if self.navigation else nullcontext(),
        ):
            self._stop.clear()
            self._thread = Thread(target=self._loop, name="nav2-triage-worker")
            self._thread.start()
            try:
                yield
            finally:
                self._stop.set()
                self._wake.set()
                self._thread.join()

    def submit(
        self,
        operation: Operation,
        target: str,
        version: int,
        key: str,
        limits: Limits | None = None,
    ) -> Job:
        if not self.ready:
            raise StoreError("unavailable", "Investigation worker unavailable")
        job = self.queue.admit(operation, target, version, key, limits)
        self._wake.set()
        return job

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            try:
                item = self.queue.claim()
                if item:
                    self.execute(item)
                    continue
            except StoreError as exc:
                if exc.code != "busy":
                    logger.error("Job worker stopped (%s)", exc.code)
                    return
            except Exception:
                logger.error("Job worker stopped unexpectedly")
                return
            self._wake.wait(1)

    def execute(self, dispatch: Dispatch) -> None:
        job = dispatch.job
        try:
            case = self.bench.repository.get(job.case_id)
            revision = case.revisions[-1]
            if revision.revision_id != job.revision_id:
                raise InputError("stale_case", "Revision changed before execution")
            package = self.bench.files.inspect(revision.material)
            self.archive(job.job_id).execute(
                package.manifest,
                resume=job.run_id,
                new_run_id=dispatch.reserved_id if job.operation == "start" else None,
                expected_input=revision.material.input_sha256,
                limits=job.limits,
            )
            return
        except (StoreError, InputError) as exc:
            code = exc.code
        except OSError:
            code = "io_error"
        except Exception:
            code = "worker_error"
        # A failed write must not leave an apparently healthy worker and a stuck job.
        try:
            self.queue.stop_job(job.job_id, code)
        except StoreError as exc:
            raise StoreError("worker_stopped", "Cannot persist job failure") from exc

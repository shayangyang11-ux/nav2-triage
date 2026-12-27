"""Immutable submissions, private numerical input and public execution receipts."""

from itertools import pairwise
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest, RunId
from nav2_triage.domain.incident import Nanoseconds, Window

MAX_SCANS = 4096
MAX_TICKS = 30_000
MAX_ATTEMPTS = 2
TIME_LIMIT_MS = 5000
MAX_INPUT = 256 * 1024
MAX_OUTPUT = 512


class ExperimentRequest(Contract):
    schema_version: Literal["experiment-request/v1"]
    template: Literal["scan_freshness/v1"]
    case_id: RunId
    version: int = Field(ge=1)
    run_id: RunId
    tick_ms: Literal[10, 20, 50] = 10


class TimingInput(Contract):
    window: Window
    tick_ms: Literal[10, 20, 50]
    timeout_ns: Nanoseconds
    scans: Annotated[
        tuple[tuple[Nanoseconds, Nanoseconds], ...], Field(min_length=1, max_length=MAX_SCANS)
    ]

    @property
    def ticks(self) -> int:
        return 1 + (int(self.window.end_ns) - 1 - int(self.window.start_ns)) // (
            self.tick_ms * 1_000_000
        )

    @model_validator(mode="after")
    def bounded(self) -> Self:
        if (
            not int(self.timeout_ns)
            or self.ticks > MAX_TICKS
            or int(self.scans[0][0]) > int(self.window.start_ns)
        ):
            raise ValueError("Missing history, disabled timeout or too many ticks")
        previous = -1
        for log, header in self.scans:
            if not previous < int(log) < int(self.window.end_ns) or not 0 < int(header) <= int(log):
                raise ValueError("Invalid or ambiguous scan order")
            previous = int(log)
        if len(self.model_dump_json().encode()) > MAX_INPUT:
            raise ValueError("Timing input too large")
        return self


class Sandbox(Contract):
    policy: Literal["trusted_timing/v1"] = "trusted_timing/v1"
    backend: Literal["windows_job", "linux_rlimit"]
    architecture: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    interpreter_sha256: Digest
    supervisor_sha256: Digest
    memory_mib: Literal[128] = 128
    cpu_seconds: Literal[2] = 2
    max_input_bytes: Literal[262144] = MAX_INPUT
    parent_exit_cleanup: Literal[True] = True
    network_isolated: Literal[False] = False


class Engine(Contract):
    # Preserve the canonical bytes of dev22 plans for read-only history.
    sandbox: Sandbox | None = Field(default=None, exclude_if=lambda value: value is None)
    name: Literal["local_timing/v1"] = "local_timing/v1"
    worker_sha256: Digest
    python: str = Field(max_length=64)
    wall_ms: Literal[5000] = TIME_LIMIT_MS
    max_ticks: Literal[30000] = MAX_TICKS
    max_scans: Literal[4096] = MAX_SCANS
    max_output_bytes: Literal[512] = MAX_OUTPUT


class TimingAnchor(Contract):
    """Small, evidence-linked projection from the independently replayed investigation."""

    event_ns: Nanoseconds
    monitor_id: Digest
    scan_id: Digest
    previous_scan_id: Digest | None
    observed_age_ns: Nanoseconds
    scan_state: Literal["stale", "fresh", "uncertain"]
    history: Literal["repeated_stamp", "advancing_stamp", "history_unclear", "not_checked"]
    alignment_ns: Nanoseconds


class Plan(Contract):
    # Omit absent anchors to keep historical plan fingerprints stable.
    anchor: TimingAnchor | None = Field(default=None, exclude_if=lambda value: value is None)
    request: ExperimentRequest
    engine: Engine
    revision_id: RunId
    input_sha256: Digest
    recording_sha256: Digest
    timing_sha256: Digest
    timeout_ns: Nanoseconds
    window: Window
    scan_count: int = Field(ge=1, le=MAX_SCANS)


class Frozen(Contract):
    plan: Plan
    timing: TimingInput

    @model_validator(mode="after")
    def bound(self) -> Self:
        if (
            self.plan.request.tick_ms != self.timing.tick_ms
            or self.plan.timeout_ns != self.timing.timeout_ns
            or self.plan.window != self.timing.window
            or self.plan.scan_count != len(self.timing.scans)
            or self.plan.timing_sha256 != fingerprint(self.timing)
        ):
            raise ValueError("Timing data differs from the approved plan")
        if anchor := self.plan.anchor:
            event = int(anchor.event_ns)
            prior = [(int(log), int(h)) for log, h in self.timing.scans if int(log) <= event]
            tolerance = int(anchor.alignment_ns)
            age = int(anchor.observed_age_ns)
            timeout = int(self.timing.timeout_ns)
            recent = [stamp for _, stamp in prior[-3:]]
            if (
                (anchor.scan_state == "stale" and age <= timeout + tolerance)
                or (anchor.scan_state == "fresh" and age + tolerance >= timeout)
                or (
                    anchor.history == "repeated_stamp"
                    and (len(recent) != 3 or len(set(recent)) != 1)
                )
                or (
                    anchor.history == "advancing_stamp"
                    and (len(recent) != 3 or not recent[0] < recent[1] < recent[2])
                )
                or not int(self.timing.window.start_ns) <= event < int(self.timing.window.end_ns)
                or not prior
                or prior[-1][0] == event
                or event - prior[-1][1] != int(anchor.observed_age_ns)
                or (len(prior) > 1) != (anchor.previous_scan_id is not None)
                or len({anchor.monitor_id, anchor.scan_id, anchor.previous_scan_id}) != 3
            ):
                raise ValueError("Monitor event does not match the frozen scan history")
        return self


class TimingResult(Contract):
    scope: Literal["timing_model_only"]
    ticks: int = Field(ge=1, le=MAX_TICKS)
    stale_ticks: int = Field(ge=0, le=MAX_TICKS)
    arrival_gap_ticks: int = Field(ge=0, le=MAX_TICKS)
    recent_arrival_stale_ticks: int = Field(ge=0, le=MAX_TICKS)
    first_stale_ns: Nanoseconds | None
    max_age_ns: Nanoseconds

    def matches(self, timing: TimingInput) -> bool:
        """Independently count grid points per arrival interval before publishing."""
        start = int(timing.window.start_ns)
        step = timing.tick_ms * 1_000_000
        timeout = int(timing.timeout_ns)
        first = None
        stale = gaps = peak = 0
        stop = timing.ticks
        for log, header in reversed(timing.scans):
            begin = max(0, (int(log) - start + step - 1) // step)
            if begin >= stop:
                continue
            peak = max(peak, start + (stop - 1) * step - int(header))
            expired = max(begin, (int(header) + timeout - start) // step + 1)
            if expired < stop:
                stale += stop - expired
                first = str(start + expired * step)
            gaps += max(0, stop - max(begin, (int(log) + timeout - start) // step + 1))
            stop = begin
        return (
            self.ticks == timing.ticks
            and self.stale_ticks == stale
            and self.arrival_gap_ticks == gaps
            and self.recent_arrival_stale_ticks == stale - gaps
            and self.first_stale_ns == first
            and self.max_age_ns == str(peak)
        )


Status = Literal[
    "queued",
    "running",
    "cancelling",
    "cancelled",
    "interrupted",
    "completed",
    "failed",
    "timed_out",
]
Problem = Literal[
    "worker_error",
    "invalid_output",
    "deadline",
    "engine_changed",
    "owner_lost",
    "operator_interrupt",
    "sandbox_unavailable",
    "resource_limit",
]


class Transition(Contract):
    status: Status
    utc: str
    issue: Problem | None = None


_NEXT: dict[Status, set[Status]] = {
    "queued": {"running", "cancelled", "failed"},
    "running": {"completed", "interrupted", "timed_out", "failed", "cancelling"},
    "cancelling": {"cancelled"},
    "interrupted": {"running", "cancelled", "failed"},
    "completed": set(),
    "failed": set(),
    "cancelled": set(),
    "timed_out": set(),
}


class Experiment(Contract):
    schema_version: Literal["experiment/v1"] = "experiment/v1"
    experiment_id: RunId
    plan: Plan
    plan_sha256: Digest
    status: Status
    attempts: int = Field(ge=0, le=MAX_ATTEMPTS)
    events: tuple[Transition, ...] = Field(min_length=1, max_length=8)
    result: TimingResult | None = None

    @model_validator(mode="after")
    def check(self) -> Self:
        if fingerprint(self.plan) != self.plan_sha256:
            raise ValueError("Plan digest mismatch")
        if (
            self.events[0].status != "queued"
            or self.events[-1].status != self.status
            or self.attempts != sum(e.status == "running" for e in self.events)
            or any(b.status not in _NEXT[a.status] for a, b in pairwise(self.events))
        ):
            raise ValueError("Invalid experiment history")
        if (self.status == "completed") != (self.result is not None):
            raise ValueError("Missing or unexpected result")
        return self

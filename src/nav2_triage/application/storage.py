"""Versioned local run records and the storage port. No database dependencies."""

from contextlib import AbstractContextManager
from typing import Literal, Protocol, Self

from pydantic import model_validator

from nav2_triage.application.investigate import Investigation
from nav2_triage.application.tools import recording_id
from nav2_triage.domain.evidence import Digest, Evidence
from nav2_triage.domain.incident import Contract
from nav2_triage.domain.verdict import Rules
from nav2_triage.harness.events import Journal

__all__ = ["Entry", "Evidence", "History", "RunStore", "Saved", "StoreError"]


class StoreError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


class Entry(Contract):
    run_id: str
    incident_id: str
    status: Literal["open", "completed", "failed", "cancelled"]
    seq: int
    updated_utc: str


class History(Contract):
    schema_version: Literal["1"] = "1"
    runs: tuple[Entry, ...]


class Saved(Contract):
    schema_version: Literal["1"] = "1"
    runtime: Literal["nt005/v1"] = "nt005/v1"
    incident_id: str
    input_sha256: Digest
    recording_sha256: Digest
    rules: Rules
    progress: Journal | None = None
    result: Investigation | None = None

    @property
    def journal(self) -> Journal:
        if self.progress:
            return self.progress
        assert self.result
        return self.result.trace

    @property
    def status(self) -> str:
        return self.result.trace.status if self.result else "open"

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if (self.progress is None) == (self.result is None):
            raise ValueError("Expected exactly one checkpoint or final result")
        j = self.journal
        if j.scope.recording_id != recording_id(j.run_id, self.input_sha256):
            raise ValueError("Checkpoint scope mismatch")
        if self.progress:
            if not j.events or j.events[-1].kind not in (
                "started",
                "intent",
                "redispatch",
                "receipt",
                "cache_hit",
                "rejected",
            ):
                raise ValueError("Not a checkpoint boundary")
            j.cancelled()  # Check the prefix against the normal event and receipt invariants.
        if self.result and (
            self.input_sha256 != self.result.input_sha256
            or self.incident_id != self.result.incident_id
            or self.recording_sha256 != self.result.recording_sha256
            or self.rules != self.result.rules
        ):
            raise ValueError("Inconsistent final result")
        return self

    def cancel(self) -> Self:
        if self.result:
            return self
        if self.progress is None:
            raise ValueError("No checkpoint")
        result = Investigation(
            incident_id=self.incident_id,
            input_sha256=self.input_sha256,
            recording_sha256=self.recording_sha256,
            rules=self.rules,
            trace=self.progress.cancelled(),
            decision=None,
        )
        return self.model_copy(update={"progress": None, "result": result})


class RunStore(Protocol):
    def writer(self, *, create: bool) -> AbstractContextManager[None]: ...
    def load(self, run_id: str) -> Saved: ...
    def save(
        self, state: Saved, previous_seq: int, evidence: tuple[Evidence, ...] = ()
    ) -> None: ...
    def cancelled(self, run_id: str) -> bool: ...
    def cancel(self, run_id: str) -> Saved: ...
    def history(self, limit: int) -> History: ...

"""Public portable inputs and receipts for the bounded scan timing gate."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from nav2_triage.application.experiments.contracts import (
    MAX_SCANS,
    Engine,
    TimingInput,
    TimingResult,
)
from nav2_triage.application.experiments.patterns import Pattern
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest

Name = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,47}$")]
Version = Annotated[str, Field(pattern=r"^[a-zA-Z0-9.+_-]{1,64}$")]
Goal = Literal["recover", "fresh", "gap", "late", "mixed"]
Status = Literal["passed", "regression", "infra_error", "not_reproduced"]
Counts = dict[Pattern, Annotated[int, Field(ge=1, le=MAX_SCANS)]]
EXIT_CODES: dict[Status, int] = {
    "passed": 0,
    "regression": 1,
    "infra_error": 3,
    "not_reproduced": 4,
}


class Scenario(Contract):
    name: Name
    goal: Goal
    timing: TimingInput

    @model_validator(mode="after")
    def bounded(self) -> Self:
        if self.timing.ticks > MAX_SCANS:
            raise ValueError("Fresh control would exceed the scan budget")
        return self


class TimingSuite(Contract):
    schema_version: Literal["timing-suite/v1"]
    cases: tuple[Scenario, ...] = Field(min_length=6, max_length=12)

    @model_validator(mode="after")
    def coverage(self) -> Self:
        goals = {c.goal for c in self.cases}
        if len({c.name for c in self.cases}) != len(self.cases):
            raise ValueError("Duplicate scenario name")
        if len({fingerprint(c.timing) for c in self.cases}) != len(self.cases):
            raise ValueError("Duplicate timing input")
        # Moving the clock origin cannot turn one recovery trace into two.
        recoveries = {
            tuple((int(t) - int(c.timing.scans[0][0]), int(t) - int(h)) for t, h in c.timing.scans)
            for c in self.cases
            if c.goal == "recover"
        }
        if len(recoveries) < 2 or not {"fresh", "gap", "late", "mixed"} <= goals:
            raise ValueError("Require two distinct recovery traces and all four guards")
        return self


class Measurement(Contract):
    name: Name
    candidate_sha256: Digest
    original: TimingResult
    candidate: TimingResult
    normal: TimingResult
    blackout: TimingResult
    before: Counts
    after: Counts


class TimingReference(Contract):
    schema_version: Literal["timing-reference/v1"]
    suite_sha256: Digest
    version: Version
    worker_sha256: Digest
    rows: tuple[Measurement, ...] = Field(min_length=6, max_length=12)


class Outcome(Contract):
    name: Name
    goal: Goal
    status: Status
    reason: Name
    expected: Measurement | None
    observed: Measurement | None
    changed: tuple[str, ...] = ()


class Reproduction(Contract):
    prior_sha256: Digest
    prior_version: Version
    prior_engine: Engine
    same_environment: bool
    same_worker: bool
    execution_id: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]


class RegressionReport(Contract):
    reproduction: Reproduction | None = Field(default=None, exclude_if=lambda v: v is None)
    schema_version: Literal["timing-regression/v1"] = "timing-regression/v1"
    scope: Literal["timing_model_only"] = "timing_model_only"
    version: Version
    engine: Engine | None
    suite_sha256: Digest
    reference_sha256: Digest | None
    reference_version: Version | None
    reference_worker_sha256: Digest | None
    status: Status
    cases: tuple[Outcome, ...] = Field(min_length=6, max_length=12)

    @property
    def exit_code(self) -> int:
        return EXIT_CODES[self.status]

    def snapshot(self) -> TimingReference:
        if (
            self.status != "passed"
            or not self.engine
            or any(c.observed is None for c in self.cases)
        ):
            raise ValueError("Only a complete passing run can produce a reference")
        return TimingReference(
            schema_version="timing-reference/v1",
            suite_sha256=self.suite_sha256,
            version=self.version,
            worker_sha256=self.engine.worker_sha256,
            rows=tuple(c.observed for c in self.cases if c.observed),
        )

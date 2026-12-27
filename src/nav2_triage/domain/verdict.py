"""D01 output contract. Measurements, decisions and their provenance remain separate."""

from typing import Literal

from pydantic import Field

from nav2_triage.domain.control_chain import Boundary as Boundary
from nav2_triage.domain.evidence import Binding, Digest, Monitor, RunId
from nav2_triage.domain.incident import Contract, Deployment, Nanoseconds, Role, Window
from nav2_triage.domain.parameters import ConfigurationReview


class Rules(Contract):
    """Engineering defaults for the synthetic baseline, not vehicle-specific calibration."""

    version: Literal["d01/1.0", "d01/1.1", "d01/1.2"] = "d01/1.2"
    source: Literal["synthetic_baseline"] = "synthetic_baseline"
    zero_linear_m_s: float = 0.01
    zero_angular_rad_s: float = 0.02
    min_stop_ns: Nanoseconds = "200000000"
    max_gap_ns: Nanoseconds = "150000000"
    alignment_ns: Nanoseconds = "50000000"
    max_response_ns: Nanoseconds = "250000000"
    max_goal_age_ns: Nanoseconds = "1000000000"


class Motion(Contract):
    role: Role
    state: Literal["stopped", "moving", "missing", "incomplete", "ambiguous", "blocked"]
    onset_ns: Nanoseconds | None = None
    sustained_ns: Nanoseconds | None = None
    max_gap_ns: Nanoseconds | None = None
    evidence_ids: tuple[Digest, ...] = ()


class Navigation(Contract):
    state: Literal[
        "executing", "succeeded", "canceled", "aborted", "ambiguous", "unknown", "blocked"
    ]
    goal_id: str | None = None
    evidence_ids: tuple[Digest, ...] = ()


class Observation(Contract):
    state: Literal["fresh", "stale", "disabled", "uncertain", "missing", "blocked"]
    monitor: Monitor | None = None
    scan_age_ns: Nanoseconds | None = None
    nearest_m: float | None = None
    issue: str | None = None
    evidence_ids: tuple[Digest, ...] = ()


Verdict = Literal[
    "no_stop_observed", "expected_stop", "boundary_localized", "mechanism_supported", "inconclusive"
]


class Decision(Contract):
    verdict: Verdict
    reason: str
    boundary: Boundary | None = None
    limitations: tuple[str, ...] = ()
    next_steps: tuple[str, ...] = ()


class Diagnosis(Contract):
    configuration: ConfigurationReview | None = Field(default=None, exclude_if=lambda v: v is None)
    schema_version: Literal["1"] = "1"
    status: Literal["completed"] = "completed"
    incident_id: str
    run_id: RunId
    input_sha256: Digest
    recording_sha256: Digest
    window: Window
    rules: Rules
    deployment: Deployment | None
    bindings: tuple[Binding, ...]
    clock_blockers: tuple[str, ...]
    warnings: tuple[str, ...]
    velocity_chain: tuple[Motion, ...]
    navigation: Navigation
    observation: Observation
    decision: Decision

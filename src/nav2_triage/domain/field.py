"""Operator context and independent observations for a bounded incident review."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.device import DeviceId
from nav2_triage.domain.evidence import Digest
from nav2_triage.domain.incident import InvestigationSpec, Nanoseconds, Window


class MotionReference(Contract):
    source: Literal["operator", "video", "external_log", "synthetic"]
    reference_id: DeviceId
    motion: Literal["stopped", "moving"]


class FieldContext(Contract):
    schema_version: Literal["field-context/v1"]
    archive_sha256: Digest
    window: Window
    history_ns: Nanoseconds = "0"
    software_version: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.+/-]{1,96}$")] | None = None
    goal_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")] | None = None
    source_timeout_ns: Nanoseconds | None = None
    observation_header_on_log_clock: bool = False
    investigation: InvestigationSpec | None = None
    reference: MotionReference | None = None

    @model_validator(mode="after")
    def bounds(self) -> Self:
        if int(self.history_ns) > int(self.window.start_ns):
            raise ValueError("History would precede the start of the time axis")
        if self.source_timeout_ns and int(self.source_timeout_ns) >= 2**64:
            raise ValueError("Source timeout exceeds uint64")
        return self


class FieldCheck(Contract):
    """Concordance with measured odometry, never a verdict about causality."""

    comparison: Literal["agrees", "conflicts", "insufficient", "unreferenced"]
    odometry: Literal["moving", "stopped", "unknown"]
    onset_ns: Nanoseconds | None
    evidence_id: Digest | None
    event_messages: int = Field(ge=0)
    history_messages: int = Field(ge=0)
    cautions: tuple[str, ...]

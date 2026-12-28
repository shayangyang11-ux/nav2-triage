"""Transport-neutral contracts for MCAP inspection. Time is always log time."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from nav2_triage.domain.contracts import Contract as Contract
from nav2_triage.domain.control_chain import CONTEXT_ROLES, DEFAULT_CHAIN, ControlChain
from nav2_triage.domain.control_chain import Role as Role
from nav2_triage.domain.device import DeviceProfile, Identifier
from nav2_triage.domain.motion import MotionProfile
from nav2_triage.domain.parameters import ParameterBinding

Nanoseconds = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,19})$")]
LocalName = Annotated[str, Field(min_length=1, max_length=1024)]
Topic = Annotated[str, Field(pattern=r"^/[^\s/]+(/[^\s/]+)*$", max_length=512)]
Count = Annotated[int, Field(ge=0)]
DecodeStatus = Literal["sample_ok", "unsupported", "no_sample", "decode_error"]
ClockDomain = Literal["system", "simulation", "unknown"]


class Window(Contract):
    start_ns: Nanoseconds
    end_ns: Nanoseconds

    @model_validator(mode="after")
    def check_range(self) -> Self:
        # The exclusive upper endpoint may include the final uint64 timestamp.
        if not int(self.start_ns) < int(self.end_ns) <= 2**64:
            raise ValueError("require 0 <= start_ns < end_ns <= 2^64")
        return self


class ClockSpec(Contract):
    """Equal source IDs explicitly identify the same log-time axis."""

    domain: ClockDomain
    source: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")]
    publish_on_log_clock: bool = False
    header_on_log_clock: bool = False


Frame = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_./-]{0,127}$")]


class InvestigationSpec(Contract):
    schema_version: Literal["invalid_source/v1"]
    logger: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.-]{1,128}$")]
    source_frame: Frame
    target_frame: Frame

    @model_validator(mode="after")
    def distinct_frames(self) -> Self:
        if self.source_frame == self.target_frame:
            raise ValueError("Expected distinct source and target frames")
        return self


class TransformQuery(Contract):
    include_static_history: bool = False
    schema_version: Literal["nav2-tf/v1"]
    target_time_ns: Nanoseconds | None = None
    max_interpolation_gap_ns: Nanoseconds

    @model_validator(mode="after")
    def valid_time(self) -> Self:
        for stamp in (self.target_time_ns, self.max_interpolation_gap_ns):
            if stamp is not None and not 0 < int(stamp) < 2**63:
                raise ValueError("Expected positive, signed 64-bit time")
        return self


class Deployment(Contract):
    """Operator-confirmed motion and observation settings."""

    motion: MotionProfile | None = Field(default=None, exclude_if=lambda v: v is None)
    device: DeviceProfile | None = Field(default=None, exclude_if=lambda v: v is None)
    investigation: InvestigationSpec | None = Field(default=None, exclude_if=lambda v: v is None)
    transform_query: TransformQuery | None = Field(default=None, exclude_if=lambda v: v is None)
    control_chain: ControlChain = Field(
        default=DEFAULT_CHAIN, exclude_if=lambda v: v == DEFAULT_CHAIN
    )

    software_version: (
        Annotated[str, Field(min_length=1, max_length=96, pattern=r"^[a-zA-Z0-9_.+/-]+$")] | None
    ) = Field(default=None, exclude_if=lambda v: v is None)
    config_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,96}$")]
    parameter_binding: ParameterBinding | None = Field(default=None, exclude_if=lambda v: v is None)
    goal_id: Annotated[str, Field(pattern="^[0-9a-f]{32}$")] | None = None
    source_timeout_ns: Nanoseconds | None = None
    stop_polygons: tuple[Annotated[str, Field(min_length=1, max_length=128)], ...] = ()

    @model_validator(mode="after")
    def validate_settings(self) -> Self:
        if self.transform_query and not (self.investigation and self.parameter_binding):
            raise ValueError("Transform queries require investigation and parameter binding")
        if self.investigation and not (self.device and self.motion):
            raise ValueError("Investigation requires explicit device and motion profiles")
        if self.source_timeout_ns and int(self.source_timeout_ns) >= 2**64:
            raise ValueError("source_timeout_ns exceeds uint64")
        if "invalid source" in self.stop_polygons:
            raise ValueError("invalid source is reserved by Collision Monitor")
        return self


def active_roles(deployment: Deployment | None) -> tuple[Role, ...]:
    chain = deployment.control_chain if deployment else DEFAULT_CHAIN
    roles = (*chain, *CONTEXT_ROLES)
    if deployment and deployment.investigation:
        roles = (*roles, Role.ROSOUT)
        if deployment.transform_query:
            return (*roles, Role.TF, Role.TF_STATIC)
    return roles


class Manifest(Contract):
    schema_version: Literal["1"]
    incident_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")]
    recording: LocalName
    expected_recording_sha256: Annotated[str, Field(pattern="^[a-f0-9]{64}$")] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    recording_adapter: Identifier = Field(
        default="ros2_mcap", exclude_if=lambda v: v == "ros2_mcap"
    )
    window: Window
    clock_domain: ClockDomain
    topics: dict[Role, Topic] = Field(default_factory=dict[Role, Topic])
    parameters: LocalName | None = None
    deployment: Deployment | None = None
    history_ns: Nanoseconds = "0"
    role_clocks: dict[Role, ClockSpec] = Field(default_factory=dict[Role, ClockSpec])

    @model_validator(mode="after")
    def check_context(self) -> Self:
        if self.topics.keys() - set(self.active_roles):
            raise ValueError("A mapped topic is outside deployment.control_chain")
        if self.role_clocks.keys() - self.topics.keys():
            raise ValueError("role_clocks requires a corresponding topic mapping")
        if int(self.history_ns) >= 2**64:
            raise ValueError("history_ns exceeds uint64")
        return self

    @property
    def active_roles(self) -> tuple[Role, ...]:
        return active_roles(self.deployment)

    @property
    def scan_start(self) -> int:
        return max(0, int(self.window.start_ns) - int(self.history_ns))

    def clock_for(self, role: Role) -> ClockSpec:
        return self.role_clocks.get(role) or ClockSpec(domain=self.clock_domain, source="recorder")


class Span(Contract):
    message_count: Count
    first_ns: Nanoseconds | None
    last_ns: Nanoseconds | None


class ChannelReport(Contract):
    channel_id: int
    topic: str
    message_type: str | None
    encoding: str
    schema_encoding: str | None
    decode_status: DecodeStatus
    file: Span
    window: Span


class Inspection(Contract):
    schema_version: Literal["1"] = "1"
    status: Literal["ok"] = "ok"
    incident_id: str
    recording_sha256: str
    size_bytes: Count
    window: Window
    clock_domain: ClockDomain
    time_basis: Literal["log_time"] = "log_time"
    read_mode: Literal["full_scan"] = "full_scan"
    has_chunk_index: bool
    file_stats: Span
    window_stats: Span
    channels: list[ChannelReport]
    missing_roles: list[Role]
    warnings: list[str]


class Failure(Contract):
    schema_version: Literal["1"] = "1"
    status: Literal["error"] = "error"
    code: str
    message: str
    exit_code: Literal[2, 3]

"""Local rolling capture configuration and the recorded retention decisions."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator
from pydantic.json_schema import SkipJsonSchema

from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.control_chain import Role
from nav2_triage.domain.incident import Count

Milliseconds = Annotated[int, Field(ge=1, le=3_600_000)]


class WindowConfig(Contract):
    schema_version: Literal["collector-window/v1"]
    pre_ms: Milliseconds
    post_ms: Milliseconds
    buffer_bytes: Annotated[int, Field(ge=1, le=128 * 1024**2)]
    max_messages: Annotated[int, Field(ge=1, le=100_000)]
    reserve_bytes: Annotated[int, Field(ge=1024**2, le=2**63 - 1)]
    repeat_role: Role | None
    repeat_ms: Milliseconds | None
    silence_ms: Milliseconds | SkipJsonSchema[None] = Field(
        default_factory=lambda: None, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def trigger_policy(self) -> Self:
        if "silence_ms" in self.model_fields_set and (
            self.silence_ms is None or self.repeat_role is None or self.silence_ms > self.pre_ms
        ):
            raise ValueError("Silence detection requires a watched role and valid pre-window")
        if (self.repeat_role is None) != (self.repeat_ms is None) or (
            self.repeat_ms is not None and self.repeat_ms > self.pre_ms
        ):
            raise ValueError(
                "Repeated stamp detection requires a role and a threshold within the pre-window"
            )
        return self


class Retention(Contract):
    config: WindowConfig
    trigger: Literal["operator", "header_repeated", "source_lost", "arrival_gap"] | None
    last_arrival_ns: Count | None = Field(default=None, exclude_if=lambda v: v is None)
    trigger_elapsed_ns: Count | None
    start_elapsed_ns: Count | None
    end_elapsed_ns: Count | None
    pre_truncated: bool
    seen: Count
    expired: Count
    evicted: Count
    unwritten: Count
    peak_buffer_bytes: Count
    min_free_bytes: Count

    def check_bounds(self, elapsed: int, stored: int) -> None:
        if self.seen != self.expired + self.evicted + self.unwritten + stored:
            raise ValueError("Window accounting does not match stored messages")
        if self.peak_buffer_bytes > self.config.buffer_bytes:
            raise ValueError("Buffer peak exceeds local limit")
        at = self.trigger_elapsed_ns
        if self.trigger == "arrival_gap":
            last = self.last_arrival_ns
            if (
                self.config.silence_ms is None
                or at is None
                or last is None
                or at - last < self.config.silence_ms * 1_000_000
                or (last < (self.start_elapsed_ns or 0) and not self.pre_truncated)
            ):
                raise ValueError("Silence trigger does not match arrival evidence")
        elif self.last_arrival_ns is not None:
            raise ValueError("Unexpected arrival evidence")
        if self.trigger is None:
            if (
                any(v is not None for v in (at, self.start_elapsed_ns, self.end_elapsed_ns))
                or stored
                or self.pre_truncated
            ):
                raise ValueError("Unexpected data before trigger")
            return
        if self.trigger in ("header_repeated", "source_lost") and self.config.repeat_role is None:
            raise ValueError("Automatic trigger disabled")
        if (
            at is None
            or at > elapsed
            or self.start_elapsed_ns != max(0, at - self.config.pre_ms * 1_000_000)
            or self.end_elapsed_ns != elapsed
            or elapsed > at + self.config.post_ms * 1_000_000
            or (at < self.config.pre_ms * 1_000_000 and not self.pre_truncated)
        ):
            raise ValueError("Invalid incident window")

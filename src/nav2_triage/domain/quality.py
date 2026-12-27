"""Workstation contract for the portable collector's measurement sidecar."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from nav2_triage.domain.collector import Channel
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.control_chain import Role
from nav2_triage.domain.evidence import Digest
from nav2_triage.domain.incident import Count
from nav2_triage.domain.retention import Retention

Delta = Annotated[str, Field(pattern=r"^(0|-?[1-9][0-9]{0,19})$")]
Metric = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Reliability = Literal["RELIABLE", "BEST_EFFORT"]
Durability = Literal["TRANSIENT_LOCAL", "VOLATILE"]


class Stamps(Contract):
    zero: Count
    unreadable: Count
    regressions: Count
    repeats: Count
    longest_repeat_ns: Count
    repeat_first: Count | None
    repeat_last: Count | None
    log_minus_header_min_ns: Delta | None
    log_minus_header_max_ns: Delta | None


class Requested(Contract):
    depth: Literal[10]
    reliability: Reliability
    durability: Durability


class Offered(Contract):
    reliability: Annotated[
        tuple[Reliability | Literal["UNKNOWN"], ...], Field(min_length=1, max_length=3)
    ]
    durability: Annotated[
        tuple[Durability | Literal["UNKNOWN"], ...], Field(min_length=1, max_length=3)
    ]


class SubscriptionQuality(Contract):
    requested: Requested
    first_offered: Offered
    last_offered: Offered
    changes: Count
    unknown_seen: bool
    incompatible_seen: bool
    reported_lost: Count | None


class ChannelQuality(Channel):
    count: Count
    first_elapsed_ns: Count | None
    last_elapsed_ns: Count | None
    rate_hz: Metric | None
    jitter_ns: Metric | None
    max_interval_ns: Count | None
    max_interval_end: Count | None
    suspected_gaps: Count | None
    trailing_silence: bool | None
    log_regressions: Count
    header: Stamps | None
    qos: SubscriptionQuality | None

    @model_validator(mode="after")
    def observations(self) -> Self:
        first, last = self.first_elapsed_ns, self.last_elapsed_ns
        if self.count:
            if first is None or last is None or first > last:
                raise ValueError("Invalid arrival window")
            span = last - first
        else:
            if first is not None or last is not None:
                raise ValueError("Empty channel cannot have arrivals")
            span = 0
        if (
            (self.count < 2) != (self.max_interval_ns is None)
            or (self.count < 2) != (self.max_interval_end is None)
            or (self.max_interval_end is not None and not 2 <= self.max_interval_end <= self.count)
            or (self.count < 3) != (self.jitter_ns is None)
            or (span == 0) != (self.rate_hz is None)
            or (self.max_interval_ns or 0) > span
            or self.log_regressions > max(0, self.count - 1)
        ):
            raise ValueError("Invalid interval measurements")
        if (self.suspected_gaps is None) != (self.trailing_silence is None) or (
            self.suspected_gaps is not None
            and (
                self.role not in (Role.ODOMETRY, Role.OBSERVATION)
                or self.suspected_gaps > self.count - 6
            )
        ):
            raise ValueError("Gap detection requires a periodic baseline")
        if h := self.header:
            if h.repeats:
                if (
                    h.repeat_first is None
                    or h.repeat_last is None
                    or not 1 <= h.repeat_first < h.repeat_last <= self.count
                    or h.repeat_last - h.repeat_first > h.repeats
                ):
                    raise ValueError("Invalid repeated stamp range")
            elif h.repeat_first is not None or h.repeat_last is not None or h.longest_repeat_ns:
                raise ValueError("Unexpected repeated stamp range")
            valid = self.count - h.zero - h.unreadable
            lo, hi = h.log_minus_header_min_ns, h.log_minus_header_max_ns
            if (
                valid < 0
                or h.repeats + h.regressions > max(0, valid - 1)
                or h.longest_repeat_ns > span
                or (valid == 0) != (lo is None)
                or (valid == 0) != (hi is None)
                or (lo is not None and hi is not None and int(lo) > int(hi))
            ):
                raise ValueError("Invalid header measurements")
        return self


class CollectorQuality(Contract):
    schema_version: Literal["collector-quality/v1"]
    mode: Literal["ros2", "offline_replay"]
    task_sha256: Digest
    recording_sha256: Digest | None
    window: Retention | None = Field(default=None, exclude_if=lambda value: value is None)
    elapsed_ns: Count
    log_regressions: Count
    channels: Annotated[tuple[ChannelQuality, ...], Field(min_length=1, max_length=len(Role))]

    @model_validator(mode="after")
    def coverage(self) -> Self:
        if len({c.topic for c in self.channels}) != len(self.channels):
            raise ValueError("Duplicate topic measurements")
        if len({c.role for c in self.channels}) != len(self.channels):
            raise ValueError("Duplicate role measurements")
        total = sum(c.count for c in self.channels)
        if self.window:
            self.window.check_bounds(self.elapsed_ns, total)
            for channel in self.channels:
                if channel.first_elapsed_ns is not None and channel.first_elapsed_ns < (
                    self.window.start_elapsed_ns or 0
                ):
                    raise ValueError("Arrival precedes selected window")
                if (
                    channel.last_elapsed_ns is not None
                    and self.window.trigger_elapsed_ns is not None
                    and (
                        channel.last_elapsed_ns
                        >= self.window.trigger_elapsed_ns + self.window.config.post_ms * 1_000_000
                    )
                ):
                    raise ValueError("Arrival outside post-trigger window")
        if self.log_regressions > max(0, total - 1) or (self.recording_sha256 is None) != (
            total == 0
        ):
            raise ValueError("Inconsistent recording coverage")
        for channel in self.channels:
            if (channel.last_elapsed_ns or 0) > self.elapsed_ns:
                raise ValueError("Arrival window exceeds recording duration")
            if (channel.qos is None) != (self.mode == "offline_replay"):
                raise ValueError("QoS observations require a live subscription")
        return self

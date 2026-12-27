"""Site-specific ROS 2 driver requirements and a fixed, data-only observation format."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.device import DeviceId, Identifier
from nav2_triage.domain.inventory import GraphTopic

Direction = Literal["publisher", "subscriber"]
RosMessage = Annotated[
    str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]*/msg/[A-Za-z][A-Za-z0-9_]*$", max_length=256)
]
Package = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,127}$")]
DomainId = Annotated[int, Field(ge=0, le=2**32 - 1)]
PolicyName = Annotated[str, Field(pattern=r"^[A-Z_]{1,48}$")]


class RequiredEndpoint(Contract):
    topic: GraphTopic
    direction: Direction
    types: Annotated[tuple[RosMessage, ...], Field(min_length=1, max_length=8)]
    node: GraphTopic | None = None


class DriverComponent(Contract):
    required: bool
    packages: Annotated[tuple[Package, ...], Field(max_length=16)] = ()
    interfaces: Annotated[tuple[RequiredEndpoint, ...], Field(min_length=1, max_length=16)]

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if len({(e.topic, e.direction, e.node) for e in self.interfaces}) != len(self.interfaces):
            raise ValueError("Duplicate endpoint requirement")
        return self


class DriverProfile(Contract):
    schema_version: Literal["driver-profile/v1"]
    device_id: DeviceId
    domain_id: DomainId | None = None
    distributions: Annotated[tuple[Identifier, ...], Field(max_length=16)] = ()
    require_mcap: bool
    components: Annotated[dict[Identifier, DriverComponent], Field(min_length=1, max_length=32)]

    @model_validator(mode="after")
    def bounded(self) -> Self:
        if not any(c.required for c in self.components.values()):
            raise ValueError("At least one required component is needed")
        if len({i.topic for c in self.components.values() for i in c.interfaces}) > 64:
            raise ValueError("At most 64 observed topics")
        if len({p for c in self.components.values() for p in c.packages}) > 128:
            raise ValueError("At most 128 package names")
        return self


class Endpoint(Contract):
    direction: Direction
    node: GraphTopic | None
    message_type: RosMessage
    reliability: PolicyName
    durability: PolicyName


class DriverSnapshot(Contract):
    schema_version: Literal["driver-snapshot/v1"]
    device_id: DeviceId
    observed_unix_s: Annotated[int, Field(ge=0)]
    ros_version: Literal["1", "2"] | None
    ros_distro: Identifier | None
    domain_id: DomainId | None
    packages: Annotated[dict[Package, bool], Field(max_length=128)] | None
    mcap_writer: bool | None
    graph_status: Literal["observed", "not_ros2", "unavailable", "timeout", "failed", "too_large"]
    topics: Annotated[dict[GraphTopic, tuple[Endpoint, ...]], Field(max_length=64)]

    @model_validator(mode="after")
    def evidence(self) -> Self:
        if self.graph_status != "observed" and self.topics:
            raise ValueError("Cannot use partial graph results")
        if self.graph_status == "observed" and self.ros_version != "2":
            raise ValueError("Driver discovery requires ROS 2")
        return self

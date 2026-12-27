"""Portable host facts and site declarations. Neither grants access to a device."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.control_chain import COMMAND_ROLES, CONTEXT_ROLES, ControlChain, Role
from nav2_triage.domain.device import DeviceId, DeviceProfile, Identifier
from nav2_triage.domain.motion import ODOMETRY, MotionProfile

_CONTEXT_TYPES = {
    Role.ODOMETRY: ODOMETRY,
    Role.NAVIGATION: "action_msgs/msg/GoalStatusArray",
    Role.MONITOR: "nav2_msgs/msg/CollisionMonitorState",
    Role.OBSERVATION: "sensor_msgs/msg/LaserScan",
    Role.ROSOUT: "rcl_interfaces/msg/Log",
    Role.TF: "tf2_msgs/msg/TFMessage",
    Role.TF_STATIC: "tf2_msgs/msg/TFMessage",
}

Label = Annotated[str, Field(pattern=r"^[^\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]{1,128}$")]
Port = Annotated[str, Field(pattern=r"^[0-9]+-[0-9]+(\.[0-9]+)*$", max_length=64)]
Tty = Annotated[str, Field(pattern=r"^tty[A-Za-z0-9_.-]{1,48}$")]
GraphTopic = Annotated[
    str, Field(pattern=r"^/[A-Za-z_][A-Za-z0-9_]*(/[A-Za-z_][A-Za-z0-9_]*)*$", max_length=512)
]
MessageType = Annotated[
    str,
    Field(
        pattern=r"^[A-Za-z][A-Za-z0-9_]*/(msg/|action/|srv/)?[A-Za-z][A-Za-z0-9_]*$", max_length=256
    ),
]


class UsbLocation(Contract):
    port: Port
    usb_id: Annotated[str, Field(pattern=r"^[0-9a-f]{4}:[0-9a-f]{4}$")]


class UsbDevice(UsbLocation):
    ttys: tuple[Tty, ...]


class PublishedTopic(Contract):
    topic: GraphTopic
    types: Annotated[tuple[MessageType, ...], Field(min_length=1)]
    publishers: Annotated[int, Field(ge=1)]


class HostInventory(Contract):
    schema_version: Literal["host-inventory/v1"]
    device_id: DeviceId
    observed_unix_s: Annotated[int, Field(ge=0)]
    board: Label | None
    architecture: Label | None
    os: Label | None
    memory_mib: Annotated[int, Field(ge=0)] | None
    root_device: Label | None
    root_medium: Literal["SD", "MMC", "unknown"]
    usb: tuple[UsbDevice, ...]
    ros_installations: tuple[Identifier, ...]
    ros_version: Literal["1", "2"] | None
    ros_distro: Identifier | None
    graph_status: Literal[
        "not_requested",
        "unknown_environment",
        "timeout",
        "unavailable",
        "unrecognized",
        "too_large",
        "observed",
    ]
    published: tuple[PublishedTopic, ...]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.published and self.graph_status != "observed":
            raise ValueError("Publisher facts require observed graph metadata")
        ports = [item.port for item in self.usb]
        ttys = [tty for item in self.usb for tty in item.ttys]
        topics = [p.topic for p in self.published]
        if any(len(items) != len(set(items)) for items in (ports, ttys, topics)):
            raise ValueError("Repeated port, serial endpoint or topic")
        return self


class ControlNodes(Contract):
    """Each intermediate node consumes the preceding topic and publishes its own."""

    publishers: dict[Role, GraphTopic]
    command_receiver: GraphTopic
    domain_id: Annotated[int, Field(ge=0, le=2**32 - 1)] | None = None


class CaptureTarget(Contract):
    """D01 topology supplied by an operator, never guessed from Linux or topic suffixes."""

    schema_version: Literal["capture-target/v1"]
    device: DeviceProfile
    motion: MotionProfile
    control_chain: ControlChain
    control_nodes: ControlNodes | None = Field(default=None, exclude_if=lambda v: v is None)
    topics: dict[Role, GraphTopic]
    serial_ports: dict[Identifier, UsbLocation] = Field(
        default_factory=dict[Identifier, UsbLocation]
    )

    def accepted_types(self, role: Role) -> tuple[str, ...]:
        return self.motion.command_types if role in COMMAND_ROLES else (_CONTEXT_TYPES[role],)

    @model_validator(mode="after")
    def unambiguous(self) -> Self:
        if self.control_nodes and set(self.control_nodes.publishers) != set(self.control_chain):
            raise ValueError("Declare one publisher node per control role and no extra nodes")
        allowed = {*self.control_chain, *CONTEXT_ROLES, Role.TF, Role.TF_STATIC, Role.ROSOUT}
        if self.topics.keys() - allowed:
            raise ValueError("Unexpected role outside declared chain")
        if len(set(self.topics.values())) != len(self.topics):
            raise ValueError("Use distinct topics for separate roles")
        if len({p.port for p in self.serial_ports.values()}) != len(self.serial_ports):
            raise ValueError("Do not assign multiple roles to one serial location")
        return self

"""Compare declared ROS connections with a single metadata snapshot, without ROS imports."""

from typing import Literal

from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.control_chain import Role
from nav2_triage.domain.drivers import DriverSnapshot, Endpoint
from nav2_triage.domain.inventory import CaptureTarget, ControlNodes

Status = Literal["blocked", "review", "matched"]


class GraphLink(Contract):
    role: Role
    topic: str | None
    expected_publisher: str | None
    expected_subscriber: str | None
    accepted_types: tuple[str, ...]
    observed: tuple[Endpoint, ...]
    blockers: tuple[str, ...]
    notes: tuple[str, ...]
    status: Status


def _qos(writer: Endpoint, reader: Endpoint, blockers: list[str], notes: list[str]) -> None:
    # DDS requested/offered ordering. SYSTEM_DEFAULT and BEST_AVAILABLE are not concrete.
    for label, offered, requested, levels in (
        ("reliability", writer.reliability, reader.reliability, ("BEST_EFFORT", "RELIABLE")),
        ("durability", writer.durability, reader.durability, ("VOLATILE", "TRANSIENT_LOCAL")),
    ):
        if offered not in levels or requested not in levels:
            notes.append(f"unknown_{label}")
        elif levels.index(offered) < levels.index(requested):
            blockers.append(f"incompatible_{label}")


def _link(
    snapshot: DriverSnapshot,
    target: CaptureTarget,
    role: Role,
    publisher: str | None,
    subscriber: str | None,
) -> GraphLink:
    topic = target.topics.get(role)
    accepted = target.accepted_types(role)
    endpoints = snapshot.topics.get(topic) if topic else None
    blockers: list[str] = []
    notes: list[str] = []
    if not topic:
        blockers.append("unmapped")
    elif endpoints is None:
        blockers.append("unobserved")
    else:
        writers = [e for e in endpoints if e.direction == "publisher"]
        sources = [e for e in writers if publisher is None or e.node == publisher]
        readers = [e for e in endpoints if e.direction == "subscriber"]
        destinations = [e for e in readers if subscriber and e.node == subscriber]
        if not sources:
            blockers.append("wrong_publisher" if writers else "no_publisher")
        if subscriber and not destinations:
            blockers.append("wrong_subscriber" if readers else "no_subscriber")
        types = {e.message_type for e in endpoints}
        if len(types) > 1:
            blockers.append("ambiguous_type")
        elif types and not types.intersection(accepted):
            blockers.append("wrong_type")
        if len(writers) > 1 and role not in (Role.TF, Role.TF_STATIC, Role.ROSOUT):
            notes.append("multiple_publishers")
        if len(destinations) > 1:
            notes.append("multiple_subscriptions")
        if not blockers and len(sources) == len(destinations) == 1:
            _qos(sources[0], destinations[0], blockers, notes)
    return GraphLink(
        role=role,
        topic=topic,
        expected_publisher=publisher,
        expected_subscriber=subscriber,
        accepted_types=accepted,
        observed=endpoints or (),
        blockers=tuple(blockers),
        notes=tuple(notes),
        status="blocked" if blockers else "review" if notes else "matched",
    )


def control_links(
    snapshot: DriverSnapshot, target: CaptureTarget, nodes: ControlNodes
) -> tuple[GraphLink, ...]:
    links: list[GraphLink] = []
    for index, role in enumerate(target.control_chain):
        if role == Role.ODOMETRY:
            receiver = None
        elif role == Role.OUTPUT:
            receiver = nodes.command_receiver
        else:
            receiver = nodes.publishers[target.control_chain[index + 1]]
        links.append(_link(snapshot, target, role, nodes.publishers[role], receiver))
    return tuple(links)


def context_links(snapshot: DriverSnapshot, target: CaptureTarget) -> tuple[GraphLink, ...]:
    return tuple(
        _link(snapshot, target, role, None, None)
        for role in sorted(target.topics.keys() - set(target.control_chain))
    )

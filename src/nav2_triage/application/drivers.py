"""Evaluate driver requirements offline, separately from recorded motion evidence."""

from pathlib import Path
from typing import Literal

from nav2_triage.application.inspect import load_document
from nav2_triage.application.ports import InputError
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.control_chain import Role
from nav2_triage.domain.drivers import DriverProfile, DriverSnapshot, Endpoint, RequiredEndpoint
from nav2_triage.domain.inventory import CaptureTarget
from nav2_triage.domain.motion import ODOMETRY

InterfaceStatus = Literal[
    "unobserved",
    "absent",
    "wrong_node",
    "ambiguous_type",
    "wrong_type",
    "multiple",
    "unverified_node",
    "matched",
]
REVIEW_STATUSES = ("multiple", "unverified_node")


class InterfaceCheck(Contract):
    expected: RequiredEndpoint
    observed: tuple[Endpoint, ...]
    status: InterfaceStatus


class ComponentCheck(Contract):
    name: str
    required: bool
    missing_packages: tuple[str, ...]
    unknown_packages: tuple[str, ...]
    interfaces: tuple[InterfaceCheck, ...]
    status: Literal["blocked", "review", "matched"]


class DriverCheck(Contract):
    schema_version: Literal["driver-check/v1"] = "driver-check/v1"
    device_id: str
    observed_unix_s: int
    ros_distro: str | None
    domain_id: int | None
    graph_status: str
    mcap_writer: bool | None
    components: tuple[ComponentCheck, ...]
    blockers: tuple[str, ...]
    notes: tuple[str, ...]
    status: Literal["blocked", "review", "matched"]


def _interface(snapshot: DriverSnapshot, expected: RequiredEndpoint) -> InterfaceCheck:
    endpoints = snapshot.topics.get(expected.topic)
    observed = tuple(e for e in endpoints or () if e.direction == expected.direction)
    selected = tuple(e for e in observed if expected.node is None or expected.node == e.node)
    status: InterfaceStatus
    if endpoints is None:
        status = "unobserved"
    elif not observed:
        status = "absent"
    elif not selected:
        status = "wrong_node"
    elif len({e.message_type for e in endpoints}) > 1:
        status = "ambiguous_type"
    elif selected[0].message_type not in expected.types:
        status = "wrong_type"
    elif len(selected) > 1 or (expected.direction == "publisher" and len(observed) > 1):
        status = "multiple"
    elif any(e.node is None for e in selected) or (
        expected.direction == "subscriber" and not expected.node
    ):
        # A recorder or GUI can be the only subscriber even when the base driver is down.
        status = "unverified_node"
    else:
        status = "matched"
    return InterfaceCheck(expected=expected, observed=observed, status=status)


def _components(profile: DriverProfile, snapshot: DriverSnapshot) -> tuple[ComponentCheck, ...]:
    results: list[ComponentCheck] = []
    packages = snapshot.packages or {}
    for name, component in profile.components.items():
        missing = tuple(p for p in component.packages if packages.get(p) is False)
        unknown = tuple(p for p in component.packages if p not in packages)
        interfaces = tuple(_interface(snapshot, i) for i in component.interfaces)
        blocked = (
            missing
            or unknown
            or any(i.status not in ("matched", *REVIEW_STATUSES) for i in interfaces)
        )
        review = any(i.status in REVIEW_STATUSES for i in interfaces)
        results.append(
            ComponentCheck(
                name=name,
                required=component.required,
                missing_packages=missing,
                unknown_packages=unknown,
                interfaces=interfaces,
                status="blocked" if blocked else "review" if review else "matched",
            )
        )
    return tuple(results)


def _capture_boundary(target: CaptureTarget, components: tuple[ComponentCheck, ...]) -> list[str]:
    """Bridge only the two driver-side signals. Nav2 itself need not yet be running."""
    issues: list[str] = []
    for role, direction, types in (
        (Role.OUTPUT, "subscriber", target.motion.command_types),
        (Role.ODOMETRY, "publisher", (ODOMETRY,)),
    ):
        topic = target.topics.get(role)
        if not topic or not any(
            c.required
            and i.expected.topic == topic
            and i.expected.direction == direction
            and i.status in ("matched", *REVIEW_STATUSES)
            and all(e.message_type in types for e in i.observed)
            for c in components
            for i in c.interfaces
        ):
            issues.append(f"capture_boundary:{role.value}")
    return issues


def check_drivers(path: Path, profile_path: Path, target_path: Path | None = None) -> DriverCheck:
    snapshot = load_document(path, DriverSnapshot)
    profile = load_document(profile_path, DriverProfile)
    target = load_document(target_path, CaptureTarget) if target_path else None
    if snapshot.device_id != profile.device_id or (
        target and target.device.device_id != profile.device_id
    ):
        raise InputError("device_mismatch", "Use the same device alias across all inputs")
    blockers: list[str] = []
    notes: list[str] = []
    if snapshot.graph_status != "observed":
        blockers.append(f"graph:{snapshot.graph_status}")
    if profile.distributions and snapshot.ros_distro not in profile.distributions:
        blockers.append("distribution_mismatch")
    if profile.domain_id is not None and snapshot.domain_id != profile.domain_id:
        blockers.append("domain_mismatch")
    if snapshot.mcap_writer is not True:
        reason = "mcap_writer_unknown" if snapshot.mcap_writer is None else "mcap_writer_missing"
        (blockers if profile.require_mcap else notes).append(reason)
    components = _components(profile, snapshot)
    for component in components:
        if component.status != "matched":
            required = component.required and component.status == "blocked"
            (blockers if required else notes).append(f"{component.name}:{component.status}")
    if target:
        blockers.extend(_capture_boundary(target, components))
    return DriverCheck(
        device_id=profile.device_id,
        observed_unix_s=snapshot.observed_unix_s,
        ros_distro=snapshot.ros_distro,
        domain_id=snapshot.domain_id,
        graph_status=snapshot.graph_status,
        mcap_writer=snapshot.mcap_writer,
        components=components,
        blockers=tuple(blockers),
        notes=tuple(notes),
        status="blocked" if blockers else "review" if notes else "matched",
    )

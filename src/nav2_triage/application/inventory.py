"""Offline host comparison and D01 publisher checks. No device I/O."""

from collections import Counter
from pathlib import Path
from typing import Literal

from nav2_triage.application.inspect import load_document
from nav2_triage.application.ports import InputError
from nav2_triage.diagnostics.capabilities import preview_device
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.control_chain import Role
from nav2_triage.domain.device import DevicePlan
from nav2_triage.domain.inventory import CaptureTarget, HostInventory


class HardwareChange(Contract):
    port: str
    before: str | None
    after: str | None


class InventoryCheck(Contract):
    schema_version: Literal["inventory-check/v1"] = "inventory-check/v1"
    inventory: HostInventory
    baseline_unix_s: int | None
    changes: tuple[HardwareChange, ...]
    plan: DevicePlan | None
    status: Literal["inventory_only", "blocked", "review", "matched"]
    blockers: tuple[str, ...]
    notes: tuple[str, ...]
    candidate_topics: tuple[str, ...]


def _changes(before: HostInventory, after: HostInventory) -> tuple[HardwareChange, ...]:
    def locations(host: HostInventory) -> dict[str, str]:
        return {item.port: " ".join((item.usb_id, *item.ttys)) for item in host.usb}

    old, new = locations(before), locations(after)
    return tuple(
        HardwareChange(port=port, before=old.get(port), after=new.get(port))
        for port in sorted(old.keys() | new.keys())
        if old.get(port) != new.get(port)
    )


def _check_graph(
    host: HostInventory, target: CaptureTarget, blockers: list[str], notes: list[str]
) -> None:
    for role in target.control_chain:
        if role not in target.topics:
            blockers.append(f"unmapped:{role.value}")
    if host.ros_version != "2":
        blockers.append("ros2_environment_required")
        return
    if host.graph_status != "observed":
        blockers.append(f"graph:{host.graph_status}")
        return
    publishers = {item.topic: item for item in host.published}
    for role, name in target.topics.items():
        expected = target.accepted_types(role)
        published = publishers.get(name)
        if not published:
            blockers.append(f"no_publisher:{role.value}:{name}")
        elif len(published.types) != 1:
            blockers.append(f"ambiguous_type:{role.value}:{name}")
        elif published.types[0] not in expected:
            blockers.append(f"wrong_type:{role.value}:{name}")
        elif published.publishers > 1 and role not in (Role.TF, Role.TF_STATIC, Role.ROSOUT):
            notes.append(f"review_publishers:{role.value}:{name}")


def check_inventory(
    path: Path, target_path: Path | None = None, baseline_path: Path | None = None
) -> InventoryCheck:
    host = load_document(path, HostInventory)
    baseline = load_document(baseline_path, HostInventory) if baseline_path else None
    target = load_document(target_path, CaptureTarget) if target_path else None
    if (baseline and baseline.device_id != host.device_id) or (
        target and target.device.device_id != host.device_id
    ):
        raise InputError("device_mismatch", "Use the same device alias across all inputs")
    changes = _changes(baseline, host) if baseline else ()
    blockers: list[str] = []
    notes: list[str] = []
    if changes:
        notes.append("review_usb_changes")
    if baseline and baseline.board != host.board:
        notes.append("review_board_change")
    if baseline and baseline.observed_unix_s >= host.observed_unix_s:
        notes.append("review_clock_order")
    counts = Counter(u.usb_id for u in host.usb if u.ttys)
    notes.extend(f"duplicate_serial_id:{key}" for key in sorted(counts) if counts[key] > 1)
    plan = preview_device(target.device) if target else None
    if target and plan:
        if "trace_velocity_chain" not in plan.enabled_tools:
            blockers.append("unsupported_d01")
        if target.motion.odometry_source != "measured":
            notes.append("verify_odometry_source")
        by_port = {u.port: u for u in host.usb}
        for role, expected in target.serial_ports.items():
            found = by_port.get(expected.port)
            if not found or expected.usb_id != found.usb_id or len(found.ttys) != 1:
                blockers.append(f"serial_mismatch:{role}:{expected.port}")
        _check_graph(host, target, blockers, notes)
    status: Literal["inventory_only", "blocked", "review", "matched"] = "inventory_only"
    if target:
        status = "blocked" if blockers else "review" if notes else "matched"
    return InventoryCheck(
        inventory=host,
        baseline_unix_s=baseline.observed_unix_s if baseline else None,
        changes=changes,
        plan=plan,
        status=status,
        blockers=tuple(blockers),
        notes=tuple(notes),
        candidate_topics=tuple(sorted(target.topics.values())) if target and not blockers else (),
    )

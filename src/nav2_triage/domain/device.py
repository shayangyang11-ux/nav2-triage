"""Data-only device descriptions and host-owned capability resolution."""

from dataclasses import dataclass
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from nav2_triage.domain.contracts import Contract

Identifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
DeviceId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}$")]
Names = Annotated[tuple[Identifier, ...], Field(max_length=64)]


class DeviceProfile(Contract):
    schema_version: Literal["device/v1"]
    device_id: DeviceId
    kind: Identifier
    capabilities: Names
    adapters: Names
    plugins: Names

    @model_validator(mode="after")
    def unique_names(self) -> Self:
        for names in (self.capabilities, self.adapters, self.plugins):
            if len(names) != len(set(names)):
                raise ValueError("Duplicate capability, adapter or plugin name")
        return self


@dataclass(frozen=True, slots=True)
class ToolRequirement:
    name: str
    capabilities: tuple[str, ...] = ()
    requires: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Plugin:
    name: str
    adapter: str
    tools: tuple[ToolRequirement, ...]
    required: tuple[str, ...] = ()
    version: str = "1"


class ExcludedTool(Contract):
    name: str
    reasons: tuple[str, ...]


class DevicePlan(Contract):
    schema_version: Literal["device-plan/v1"] = "device-plan/v1"
    device_id: str
    kind: str
    basis: Literal["declaration", "recording"]
    status: Literal["available", "limited", "unsupported"]
    enabled_tools: tuple[str, ...]
    excluded_tools: tuple[ExcludedTool, ...]
    issues: tuple[str, ...]


def resolve_device(
    device: DeviceProfile,
    plugins: tuple[Plugin, ...],
    *,
    unavailable: dict[str, tuple[str, ...]] | None = None,
) -> DevicePlan:
    """Apply host policy in prerequisite order. A declaration never loads executable code."""
    issues: list[str] = []
    enabled: list[str] = []
    excluded: list[ExcludedTool] = []
    installed = {p.name: p for p in plugins}
    adapters = {p.adapter for p in plugins}
    issues.extend(f"unknown_adapter:{a}" for a in device.adapters if a not in adapters)
    issues.extend(f"unknown_plugin:{p}" for p in device.plugins if p not in installed)
    if not device.plugins:
        issues.append("no_plugin_requested")
    for plugin in plugins:
        if plugin.name not in device.plugins:
            continue
        common: list[str] = []
        common.extend(
            f"missing_capability:{c}" for c in plugin.required if c not in device.capabilities
        )
        if unavailable:
            common.extend(unavailable.get(plugin.name, ()))
        if plugin.adapter not in device.adapters:
            common.append(f"missing_adapter:{plugin.adapter}")
        issues.extend(common)
        for tool in plugin.tools:
            reasons = [*common]
            reasons.extend(
                f"missing_capability:{c}" for c in tool.capabilities if c not in device.capabilities
            )
            reasons.extend(f"requires_tool:{t}" for t in tool.requires if t not in enabled)
            if unavailable:
                reasons.extend(unavailable.get(tool.name, ()))
            if reasons:
                excluded.append(ExcludedTool(name=tool.name, reasons=tuple(reasons)))
            else:
                enabled.append(tool.name)
    return DevicePlan(
        device_id=device.device_id,
        kind=device.kind,
        basis="recording" if unavailable is not None else "declaration",
        status="unsupported" if not enabled else "limited" if issues or excluded else "available",
        enabled_tools=tuple(enabled),
        excluded_tools=tuple(excluded),
        issues=tuple(issues),
    )

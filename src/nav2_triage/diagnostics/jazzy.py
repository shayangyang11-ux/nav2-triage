"""Nav2 Jazzy Collision Monitor defaults and typed parameter inheritance."""

import re
from decimal import Decimal
from typing import cast

from nav2_triage.domain.parameters import (
    MonitorSettings,
    ParameterBinding,
    ParameterSnapshot,
    SourceSettings,
    ZoneSettings,
)


def _seconds(value: object) -> str:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError("Expected decimal seconds")
    ns = value * 1_000_000_000
    if ns != int(ns) or not 0 <= ns < 2**63:
        raise ValueError("Invalid duration")
    return str(int(ns))


def _names(value: object, limit: int) -> tuple[str, ...]:
    if not isinstance(value, tuple) or len(cast(tuple[object, ...], value)) > limit:
        raise ValueError("Expected name list")
    items = cast(tuple[object, ...], value)
    if any(
        not isinstance(v, str) or not re.fullmatch("[A-Za-z_][A-Za-z0-9_]{0,95}", v) for v in items
    ) or len(items) != len(set(items)):
        raise ValueError("Invalid or duplicate names")
    return cast(tuple[str, ...], items)


def normalize(
    binding: ParameterBinding, digest: str, params: dict[str, object], *, transforms: bool = False
) -> ParameterSnapshot:
    namespace = binding.node.rpartition("/")[0]
    defaults: list[str] = []

    def read(name: str, default: object) -> object:
        if any(key.startswith(name + ".") for key in params):
            raise ValueError("Expected a scalar parameter")
        if name not in params:
            defaults.append(name)
            return default
        return params[name]

    def topic(name: str, default: str) -> str:
        value = read(name, default)
        if not isinstance(value, str):
            raise ValueError("Expected topic")
        if not value or value.startswith("/"):
            return value
        return namespace + "/" + value

    missing = [key for key in ("observation_sources", "polygons") if key not in params]
    sources = _names(params.get("observation_sources", ()), 32)
    zones = _names(params.get("polygons", ()), 64)
    if set(sources) & set(zones):
        raise ValueError("Shared source and zone identifier")
    missing.extend(
        f"{zone}.{field}"
        for zone in zones
        for field in ("type", "action_type")
        if f"{zone}.{field}" not in params
    )
    if missing:
        return ParameterSnapshot(
            binding=binding, sha256=digest, settings=None, missing=tuple(missing)
        )

    timeout = _seconds(read("source_timeout", Decimal("2")))
    resolved: list[SourceSettings] = []
    for name in sources:
        key = name + ".source_timeout"
        if name in params or any(k.startswith(key + ".") for k in params):
            raise ValueError("Invalid observation source")
        resolved.append(
            SourceSettings.model_validate(
                dict(
                    name=name,
                    kind=read(name + ".type", "scan"),
                    enabled=read(name + ".enabled", True),
                    topic=topic(name + ".topic", "scan"),
                    timeout_ns=_seconds(params[key]) if key in params else timeout,
                    timeout_origin="source"
                    if key in params
                    else "node"
                    if "source_timeout" in params
                    else "jazzy_default",
                )
            )
        )
    polygons = tuple(
        ZoneSettings.model_validate(
            dict(
                name=name,
                kind=params[name + ".type"],
                action=params[name + ".action_type"],
                enabled=read(name + ".enabled", True),
            )
        )
        for name in zones
    )
    settings = MonitorSettings.model_validate(
        dict(
            base_shift_correction=read("base_shift_correction", True) if transforms else None,
            odom_frame=read("odom_frame_id", "odom") if transforms else None,
            sources=tuple(resolved),
            zones=polygons,
            base_frame=read("base_frame_id", "base_footprint"),
            transform_tolerance_ns=_seconds(read("transform_tolerance", Decimal("0.1"))),
            node_timeout_ns=timeout,
            state_topic=topic("state_topic", "") or None,
            input_topic=topic("cmd_vel_in_topic", "cmd_vel_smoothed"),
            output_topic=topic("cmd_vel_out_topic", "cmd_vel"),
            defaults=tuple(defaults),
        )
    )
    return ParameterSnapshot(binding=binding, sha256=digest, settings=settings)

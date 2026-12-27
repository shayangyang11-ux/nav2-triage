"""Strict action decoding, immutable tool catalogue and live per-call authorization."""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from types import MappingProxyType

from nav2_triage.harness.protocol import (
    ACTIONS,
    Action,
    CacheScope,
    Handler,
    Inspect,
    Receipt,
    Scope,
    ToolSpec,
)


class Halt(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _unique(items: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Duplicate JSON key")
    return result


def decode(text: str) -> Action:
    # JSON decoders normally accept duplicate keys and silently keep the last value.
    if len(text.encode("utf-8")) > 16384:
        raise ValueError("Action exceeds wire limit")
    json.loads(text, object_pairs_hook=_unique)
    return ACTIONS.validate_json(text, strict=True)


@dataclass(frozen=True, slots=True)
class Tool:
    spec: ToolSpec
    handler: Handler


Authorize = Callable[[str, Scope], bool]
Eligible = Callable[[str, tuple[Receipt, ...]], bool]


class Registry:
    def __init__(self, tools: tuple[Tool, ...], *, eligible: Eligible | None = None) -> None:
        self._eligible = eligible
        entries: dict[str, Tool] = {}
        for tool in tools:
            name = tool.spec.name
            if name in entries or not set(tool.spec.requires) <= entries.keys():
                raise ValueError("Duplicate tool or prerequisite missing from ordered registry")
            entries[name] = tool
        self._entries = MappingProxyType(entries)
        self.specs = tuple(t.spec for t in tools)

    def available(
        self, scope: Scope, receipts: tuple[Receipt, ...], allow: Authorize
    ) -> tuple[ToolSpec, ...]:
        done = {r.tool for r in receipts}
        return tuple(
            s
            for s in self.specs
            if set(s.requires) <= done
            and allow(s.name, scope)
            and (self._eligible is None or self._eligible(s.name, receipts))
        )

    def resolve(
        self, action: Inspect, scope: Scope, snapshot: tuple[ToolSpec, ...], allow: Authorize
    ) -> Tool:
        if action.arguments != scope:
            raise Halt("scope_denied")
        tool = self._entries.get(action.tool)
        if tool is None or tool.spec not in snapshot or not allow(action.tool, scope):
            raise Halt("tool_denied")
        return tool


def query_key(action: Inspect, spec: ToolSpec, namespace: CacheScope | None = None) -> str:
    # The opaque recording ID already includes both run ID and input fingerprint.
    if namespace:
        material = ["query/v2", namespace.model_dump(), spec.model_dump(), action.model_dump()]
        return hashlib.sha256(
            json.dumps(material, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
    return hashlib.sha256((spec.version + ":" + action.model_dump_json()).encode()).hexdigest()

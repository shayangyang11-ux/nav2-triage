"""Bounded model input. Retain whole call/result pairs, never cut through a receipt."""

import hashlib
from typing import Protocol

from nav2_triage.harness.policy import Halt
from nav2_triage.harness.protocol import Context, Guidance, Receipt, Scope, ToolSpec


class ContextLimits(Protocol):
    @property
    def output_tokens(self) -> int: ...

    @property
    def context_bytes(self) -> int: ...


def fingerprint(context: Context) -> str:
    return hashlib.sha256(context.model_dump_json().encode()).hexdigest()


def build_context(
    step: int,
    scope: Scope,
    tools: tuple[ToolSpec, ...],
    receipts: tuple[Receipt, ...],
    feedback: str | None,
    limits: ContextLimits,
    guidance: Guidance | None = None,
) -> Context:
    if guidance:
        fresh = {t.name: t for t in tools if not any(r.tool == t.name for r in receipts)}
        options = guidance.options
        if (
            len({o.tool for o in options}) != len(options)
            or any(o.tool not in fresh or o.timeout_ms != fresh[o.tool].timeout_ms for o in options)
            or any(
                i > sum(not r.cached_from for r in receipts)
                for c in guidance.candidates
                for i in c.references
            )
            or (options and (guidance.tools_left == 0 or guidance.steps_left == 1))
        ):
            raise Halt("invalid_guidance")
    # Keep original evidence anchors. Older duplicate cache hits carry no new facts.
    kept = tuple(r for i, r in enumerate(receipts) if not r.cached_from or i == len(receipts) - 1)
    context = Context(
        step=step,
        scope=scope,
        tools=tools,
        receipts=kept,
        feedback=feedback,
        output_limit=limits.output_tokens,
        guidance=guidance,
    )
    if len(context.model_dump_json().encode()) > limits.context_bytes:
        raise Halt("context_limit")
    return context

"""Reconstruct per-step accounting from committed events, without a provider or a snapshot."""

from typing import Literal

from nav2_triage.harness.events import Trace
from nav2_triage.harness.protocol import Count, Name, Wire


class StepCost(Wire):
    step: Count
    offered: tuple[Name, ...]
    ranked: tuple[Name, ...]
    selected: Name | None
    outcome: Name
    attempts: Count
    executions: Count
    cache_hit: bool
    elapsed_ms: Count
    model_us: Count | None
    tool_us: Count | None
    input_units: Count
    output_units: Count
    cost_microcny: Count | None
    cost_microusd: Count | None


class Ledger(Wire):
    schema_version: Literal["runtime/v1"] = "runtime/v1"
    run_id: str
    accounting: Literal["offline_bytes", "provider_tokens"]
    outcome: Literal["submitted", "collected", "failed", "refused", "cancelled"]
    reason: Name
    usage_known: bool
    elapsed_ms: Count
    steps: tuple[StepCost, ...]


def ledger(trace: Trace) -> Ledger:
    """Retries share a step. Redispatch consumes another execution. Never price unknown usage at zero."""
    rows: list[StepCost] = []
    previous = 0
    for i in range(1, trace.metrics.steps + 1):
        events = [e for e in trace.events if e.step == i]
        if not events:
            raise ValueError("Missing runtime step")
        requests = [e for e in events if e.kind == "request"]
        first = requests[0] if requests else None
        guidance = first.guidance if first else None
        responses = [e for e in events if e.kind in ("retry", "response")]
        charges = [e.usage for e in responses if e.usage]
        intent = next((e for e in events if e.kind == "intent"), None)
        receipt = next((e for e in events if e.kind in ("receipt", "cache_hit")), None)
        validation = next((e for e in events if e.kind == "validating"), None)
        hit = bool(receipt and receipt.kind == "cache_hit")
        end = trace.metrics.elapsed_ms if i == trace.metrics.steps else events[-1].elapsed_ms
        known = trace.metrics.usage_known or i < trace.metrics.steps
        selected = intent.tool if intent else validation.code if validation else None
        if not selected and validation and trace.accepted and events[-1].kind == "completed":
            selected = trace.accepted.kind
        measured = [e.duration_us for e in responses if e.duration_us is not None]
        rows.append(
            StepCost(
                step=i,
                offered=first.offered or () if first else (),
                ranked=tuple(o.tool for o in guidance.options) if guidance else (),
                selected=selected,
                outcome=events[-1].code or events[-1].kind,
                attempts=len(requests),
                executions=int(bool(intent) and not hit)
                + sum(e.kind == "redispatch" for e in events),
                cache_hit=hit,
                elapsed_ms=end - previous,
                model_us=sum(measured) if measured and len(measured) == len(requests) else None,
                tool_us=receipt.duration_us if receipt else None,
                input_units=sum(c.input_tokens for c in charges),
                output_units=sum(c.output_tokens for c in charges),
                cost_microcny=sum(c.cost_microcny for c in charges) if known else None,
                cost_microusd=sum(c.cost_microusd for c in charges) if known else None,
            )
        )
        previous = end
    outcome: Literal["submitted", "collected", "failed", "refused", "cancelled"]
    if trace.status == "cancelled":
        outcome = "cancelled"
    elif trace.status == "failed":
        outcome = "refused" if trace.reason == "model_refusal" else "failed"
    else:
        outcome = "collected" if trace.reason == "collect" else "submitted"
    return Ledger(
        run_id=trace.run_id,
        accounting=trace.accounting,
        outcome=outcome,
        reason=trace.reason,
        usage_known=trace.metrics.usage_known,
        elapsed_ms=trace.metrics.elapsed_ms,
        steps=tuple(rows),
    )

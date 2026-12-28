"""Budgeted hypothesis checks. The verifier has no policy preference."""

from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.application.stop_inquiry import digest
from nav2_triage.diagnostics.stamp_hypotheses import NAMES, choose, conclusion, remaining
from nav2_triage.domain.collector import fingerprint
from nav2_triage.harness.events import Limits
from nav2_triage.harness.loop import Run
from nav2_triage.harness.policy import Registry, Tool
from nav2_triage.harness.protocol import (
    Citation,
    Collect,
    Fact,
    Inspect,
    Rejection,
    Result,
    Scope,
    Submit,
    ToolSpec,
)

PER_REQUEST = 10240


def action(name, context):
    if name in {spec.name for spec in context.tools}:
        return Inspect(kind="inspect", tool=name, arguments=context.scope)
    refs = tuple(
        Citation(call_id=r.call_id, evidence_ids=r.result.evidence_ids) for r in context.receipts
    )
    if name in ("ambiguous", "conflict"):
        return Collect(kind="collect", need=name, citations=refs)
    if name not in NAMES:
        raise ValueError("Unknown action")
    return Submit(kind="submit", verdict=name, citations=refs)


def readings(receipts):
    return {r.tool: int(r.result.get("published_ns")) for r in receipts}


class Selector(ScriptedModel):
    def __init__(self, table, forward):
        self.model_id = "stamp_tree_v1" if forward else "stamp_greedy_v1"
        self.table = table
        self.forward = forward

    def select(self, context):
        return action(choose(self.table, readings(context.receipts), forward=self.forward), context)


def compatible(table, seen):
    return [NAMES[i] for i in remaining(table, seen)]


def run(panel, model):
    table = panel.table
    scope = Scope(
        recording_id=panel.identity,
        start_ns="0",
        end_ns=str(1 + max(int(p.frames[-1][0]) for p in panel.probes)),
    )

    def result(name):
        probe = panel.probes[int(name[1:])]
        return Result(
            status="ok",
            facts=(Fact(name="published_ns", value=probe.published_ns),),
            evidence_ids=(digest(scope.recording_id, name, fingerprint(probe)),),
        )

    def tool(name):
        return Tool(ToolSpec(name=name), lambda _: result(name))

    def verify(proposal, receipts):
        seen = readings(receipts)
        if len(seen) != len(receipts) or any(r.result != result(r.tool) for r in receipts):
            return Rejection(code="unexpected_probe")
        survivors = remaining(table, seen)
        token = conclusion(survivors)
        if (
            token == "ambiguous"
            and len(seen) < 2
            and any(len({row[i] for i in survivors}) > 1 for row in table.values())
        ):
            return Rejection(code="unused_probe")
        if (
            isinstance(proposal, Collect)
            and token == proposal.need
            and token in ("conflict", "ambiguous")
        ):
            return token
        if isinstance(proposal, Submit) and len(survivors) == 1 and token == proposal.verdict:
            return token
        return Rejection(code="unsupported_claim")

    registry = Registry(
        tuple(tool(k) for k in table),
        eligible=lambda n, r: len(r) < 2 and all(t.tool != n for t in r),
    )
    cloud = model.accounting == "provider_tokens"
    trace, claim = Run(
        run_id=digest(panel.identity, model.model_id)[:32],
        scope=scope,
        model=model,
        registry=registry,
        allow=lambda n, s: s == scope and n in table,
        verify=verify,
        limits=Limits(
            tools=2,
            steps=3,
            output_tokens=256 if cloud else 1024,
            cost_microcny=3 * PER_REQUEST if cloud else 0,
            wall_ms=100000,
        ),
    ).run()
    seen = {}
    history = []
    for receipt in trace.receipts:
        seen[receipt.tool] = int(receipt.result.get("published_ns"))
        history.append(
            dict(
                probe=receipt.tool,
                published_ns=str(seen[receipt.tool]),
                remaining=compatible(table, seen),
                id=receipt.result.evidence_ids[0],
            )
        )
    # Withhold all unselected measurements and controls until the run terminates.
    evidence = panel.probes + panel.controls
    outcomes = [int(p.published_ns) for p in evidence]
    possible = [
        i
        for i in range(len(NAMES))
        if all(p.predict()[i] == value for p, value in zip(evidence, outcomes, strict=True))
    ]
    misses = [
        i
        for i, p in enumerate(evidence)
        if claim in NAMES and p.predict()[NAMES.index(claim)] != outcomes[i]
    ]
    return dict(
        status=trace.status,
        reason=trace.reason,
        claim=claim,
        assessment="recheck" if misses or claim is None else claim,
        history=history,
        accepted=trace.accepted.model_dump(mode="json") if trace.accepted else None,
        held_out=len(evidence) - len(history),
        refuted_by=misses,
        full_candidates=[NAMES[i] for i in possible],
        verified_unique=bool(claim in NAMES and not misses and len(possible) == 1),
        requests=trace.metrics.attempts,
        usage_known=trace.metrics.usage_known,
        usage=trace.metrics.usage.model_dump(),
        rejected=trace.metrics.rejected,
        models=[e.returned_model for e in trace.events if e.returned_model],
    )


def summary(rows):
    return dict(
        cases=len(rows),
        verified=sum(r["verified_unique"] for r in rows),
        probes=sum(len(r["history"]) for r in rows),
        first=sum(r["verified_unique"] and len(r["history"]) == 1 for r in rows),
        incomplete=sum(r["claim"] is None for r in rows),
        refuted=sum(bool(r["refuted_by"]) for r in rows),
        ambiguous=sum(r["assessment"] == "ambiguous" for r in rows),
        conflicts=sum(r["assessment"] == "conflict" for r in rows),
        attempts=sum(r["requests"] for r in rows),
        metered=all(r["usage_known"] for r in rows),
        estimated_microcny=sum(r["usage"].get("cost_microcny", 0) for r in rows),
    )

"""Shared investigation runtime. The planner has no input from the scoring archive."""

from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.application.stop_inquiry import digest
from nav2_triage.harness.events import Limits
from nav2_triage.harness.loop import Run
from nav2_triage.harness.policy import Registry, Tool
from nav2_triage.harness.protocol import (
    Citation,
    Inspect,
    Rejection,
    Result,
    Scope,
    Submit,
    ToolSpec,
)

from .program import MAX_READS, READS, RESERVE, TICKET, compile_plan


def receipt(name, reads=READS):
    return Result(status="ok", facts=(), evidence_ids=(digest(name, reads[name]),))


def seen(context):
    return {r.tool: READS[r.tool] for r in context.receipts}


def action(model, context, decision, validate=compile_plan):
    name = decision["action"]
    if name != "submit":
        if set(decision) != {"action"} or name not in [t.name for t in context.tools]:
            raise ValueError("Unknown read")
        return Inspect(kind="inspect", tool=name, arguments=context.scope)
    if set(decision) != {"action", "runs"}:
        raise ValueError("Invalid submission")
    plan = decision["runs"]
    validate(plan)
    model.plan = plan
    refs = tuple(
        Citation(call_id=r.call_id, evidence_ids=r.result.evidence_ids) for r in context.receipts
    )
    return Submit(kind="submit", verdict="p" + digest(plan)[:63], citations=refs)


def search(source):
    # Subscriber-count gates + durable history motivate swapping adjacent actions.
    branch = source["publish"]
    endpoints = source["endpoints"]
    orders = [["join", "publish"]]
    if "get_subscription_count()" in branch and "transient_local()" in endpoints:
        orders.append(["publish", "join"])
    full = []
    delta = []
    for stem, channel in (("costmap", "grid"), ("costmap_raw", "raw")):
        if stem + "_pub_->publish(" in branch:
            full.append("expect_" + channel)
        if stem + "_update_pub_->publish(" in branch:
            delta.append("expect_" + channel + "_update")
    steps = full.copy()
    if delta:
        steps.extend(["edit", *delta, *[c.replace("expect_", "absent_") for c in full]])
        if "getSizeInCellsX()" in branch:
            steps.extend(["resize", *full])
    return [order + steps for order in orders]


class Rules(ScriptedModel):
    model_id = "k7_search"
    plan = None

    def select(self, context):
        source = seen(context)
        for name in ("publish", "endpoints"):
            if name not in source:
                return action(self, context, {"action": name})
        return action(self, context, dict(action="submit", runs=search(source)))


def design(
    model,
    *,
    revision_id=None,
    ticket=TICKET,
    reads=READS,
    max_reads=MAX_READS,
    validate=compile_plan,
):
    steps = 1 if revision_id else max_reads + 1
    scope = Scope(recording_id=revision_id or digest(ticket, reads), start_ns="0", end_ns="1")

    def tool(name):
        return Tool(ToolSpec(name=name), lambda _: receipt(name, reads))

    def verify(proposal, receipts):
        if any(r.result != receipt(r.tool, reads) for r in receipts):
            return Rejection(code="invalid_evidence")
        if (
            not isinstance(proposal, Submit)
            or not model.plan
            or proposal.verdict != "p" + digest(model.plan)[:63]
        ):
            return Rejection(code="invalid_program")
        validate(model.plan)
        return model.plan

    cloud = model.accounting == "provider_tokens"
    trace, plan = Run(
        run_id=digest(scope.recording_id, model.model_id)[:32],
        scope=scope,
        model=model,
        registry=Registry(
            () if revision_id else tuple(tool(t) for t in reads),
            eligible=lambda name, rs: len(rs) < max_reads and all(r.tool != name for r in rs),
        ),
        allow=lambda name, s: s == scope and name in reads,
        verify=verify,
        limits=Limits(
            steps=steps,
            tools=max_reads,
            output_tokens=512 if cloud else 1024,
            cost_microcny=steps * RESERVE if cloud else 0,
        ),
    ).run()
    return dict(
        status=trace.status,
        reason=trace.reason,
        reads=[r.tool for r in trace.receipts],
        citations=[r.result.evidence_ids[0] for r in trace.receipts],
        runs=plan,
        calls=trace.metrics.attempts if cloud else 0,
        usage=trace.metrics.usage.model_dump() if cloud and trace.metrics.usage_known else None,
    )


def baselines():
    # Project handleCostmapUpdateMsgs' early raw full + update checks onto the fixture.
    proxy = [["join", "publish", "expect_raw", "edit", "expect_raw_update", "absent_raw"]]
    return {
        "upstream_projection": dict(status="projected", reads=[], calls=0, runs=proxy),
        "enhanced": design(Rules()),
    }

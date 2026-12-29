"""Same Harness, catalogue, evidence and stopping budget for every policy."""

from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.application.stop_inquiry import digest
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

from .cases import CODE, FINALS, TOOLS

RESERVE = 10240
GAPS = ("need_motion", "need_runtime", "conflict", "unresolved")


def observe(receipts):
    return {r.tool: project({f.name: f.value for f in r.result.facts}) for r in receipts}


def project(row):
    return {"cpp": CODE[row["excerpt"]]} if "excerpt" in row else row


def action(name, context):
    if name in {t.name for t in context.tools}:
        return Inspect(kind="inspect", tool=name, arguments=context.scope)
    if name not in FINALS:
        raise ValueError("Unavailable action")
    refs = tuple(
        Citation(call_id=r.call_id, evidence_ids=r.result.evidence_ids) for r in context.receipts
    )
    if name in GAPS:
        return Collect(kind="collect", need=name, citations=refs)
    return Submit(kind="submit", verdict=name, citations=refs)


def interpret(seen):
    motion = seen.get("motion", {})
    runtime = seen.get("runtime", {})
    if motion.get("status") == "unavailable":
        return "need_motion"
    if runtime.get("status") == "unavailable":
        return "need_runtime"
    value = runtime.get("stamp_option")
    if value not in ("true", "false", "undeclared") or not motion:
        return "unresolved"
    code = seen.get("source", {}).get("cpp", "")
    pair = seen.get("paired_test", {})
    repeats = int(motion["same_stamp"]) > 0
    if value == "undeclared":
        if "cmd_vel->header = command_->header;" not in code:
            return "unresolved"
        return "legacy" if repeats else "conflict"
    if "+ delta_time_since_last_command" not in code and not (
        int(pair.get("false_same_stamp", 0)) > 0 and pair.get("true_same_stamp") == "0"
    ):
        return "unresolved"
    if repeats == (value == "true"):
        return "conflict"
    return "disabled" if repeats else "enabled"


def review(claim, seen):
    """Post-run only. Never turn a contradicted claim into a credited answer."""
    finding = interpret(seen)
    if finding == "conflict":
        return dict(state="hold", next_check="bind_trace_and_runtime", finding=finding)
    if finding == "need_motion" or "motion" not in seen:
        return dict(state="hold", next_check="capture_io", finding=finding)
    if finding == "need_runtime" or "runtime" not in seen:
        return dict(state="hold", next_check="read_effective_parameter", finding=finding)
    if finding == "unresolved" or claim != finding:
        return dict(state="hold", next_check="verify_implementation", finding=finding)
    return dict(state="supported", next_check="none", finding=finding)


class Rules(ScriptedModel):
    def __init__(self, fixed=False):
        self.fixed = fixed
        self.model_id = "deployment_fixed" if fixed else "deployment_adaptive"

    def select(self, context):
        seen = observe(context.receipts)
        verdict = interpret(seen)
        if self.fixed:
            order = ("source", "runtime", "motion")
        elif verdict != "unresolved":
            order = ()
        else:
            option = seen.get("runtime", {}).get("stamp_option")
            order = ("motion", "runtime", "source" if option == "undeclared" else "paired_test")
        return action(next((t for t in order if t not in seen), verdict), context)


def investigate(case, model):
    scope = Scope(recording_id=case.origin, start_ns="0", end_ns="3000000000")

    def read(name):
        facts = case.tools[name]
        return Result(
            status="ok" if "status" not in facts else "no_data",
            facts=tuple(Fact(name=k, value=v) for k, v in sorted(facts.items())),
            evidence_ids=(digest(case.origin, name, project(facts)),),
        )

    def tool(name):
        return Tool(ToolSpec(name=name), lambda _: read(name))

    registry = Registry(
        tuple(tool(t) for t in TOOLS),
        eligible=lambda n, rs: len(rs) < 3 and all(r.tool != n for r in rs),
    )

    def verify(proposal, receipts):
        # Validate references only. Never feed correctness back into the search.
        if any(r.result != read(r.tool) for r in receipts):
            return Rejection(code="invalid_evidence")
        token = proposal.need if isinstance(proposal, Collect) else proposal.verdict
        return token if token in FINALS else Rejection(code="invalid_result")

    cloud = model.accounting == "provider_tokens"
    trace, claim = Run(
        run_id=digest(case.origin, model.model_id)[:32],
        scope=scope,
        model=model,
        registry=registry,
        allow=lambda name, s: s == scope and name in TOOLS,
        verify=verify,
        limits=Limits(
            steps=4,
            tools=3,
            output_tokens=256 if cloud else 1024,
            cost_microcny=4 * RESERVE if cloud else 0,
        ),
    ).run()
    seen = observe(trace.receipts)
    return dict(
        status=trace.status,
        reason=trace.reason,
        claim=claim,
        order=list(seen),
        observed=seen,
        references={r.tool: r.result.evidence_ids[0] for r in trace.receipts},
        calls=trace.metrics.attempts if cloud else 0,
        usage=trace.metrics.usage.model_dump() if cloud and trace.metrics.usage_known else None,
    )

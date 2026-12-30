"""Investigate a single deployment snapshot using only requested evidence."""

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

TOOLS = ("traffic", "controller", "smoother", "driver", "supervisor")
FINDINGS = {
    "delivered": "窗口内有正向指令送达。若车未动需另查驱动反馈。",
    "silent": "源端没有发送。先核对任务状态和指令使能。",
    "inactive": "平滑器未激活。核对 supervisor.json 与生命周期转换记录。",
    "input_topic": "平滑器输入话题不一致。比对 controller.json 输出与 smoother.json 输入。",
    "input_type": "平滑器输入类型不一致。核对上游与平滑器的消息类型设置。",
    "output_topic": "平滑器输出话题不一致。比对 smoother.json 输出与 driver.json 输入。",
    "output_type": "平滑器输出类型不一致。核对平滑器与驱动的消息类型设置。",
    "conflict": "配置与同轮观测矛盾。核对命名空间和批次后重新取证。",
    "unresolved": "证据不足。补采相关端点、匹配和生命周期状态。",
}
GAPS = {"conflict", "unresolved"}


def project(snapshot):
    files = snapshot["files"]
    graph = snapshot["graph"]
    result = {"traffic": snapshot["traffic"]}
    for name, port, direction, index in (
        ("controller", "controller", "output", 0),
        ("driver", "driver", "input", 1),
    ):
        if name in files and port in graph:
            result[name] = dict(
                config=files[name][direction],
                format=files[name]["type"],
                actual=graph[port][0],
                wire=graph[port][1],
                matched=snapshot["matched"][index],
            )
            if name == "controller":
                result[name]["enabled"] = files[name]["enabled"]
    if "smoother" in files and {"input", "output"} <= graph.keys():
        result["smoother"] = dict(
            rx=files["smoother"]["input"],
            tx=files["smoother"]["output"],
            format=files["smoother"]["type"],
            actual_rx=graph["input"][0],
            actual_tx=graph["output"][0],
            wire_rx=graph["input"][1],
            wire_tx=graph["output"][1],
        )
    if "supervisor" in files and "state" in snapshot:
        result["supervisor"] = dict(
            activate=files["supervisor"]["activate"], state=snapshot["state"]
        )
    return result


def observed(receipts):
    return {r.tool: {f.name: f.value for f in r.result.facts} for r in receipts}


def resolve(seen):
    """Return the next useful read or a terminal finding, with no case identifier."""
    if "traffic" not in seen:
        return "traffic"
    t = seen["traffic"]
    if not t:
        return "unresolved"
    sent, filtered, received = (int(t[k]) > 0 for k in ("sent", "filtered", "received"))
    if (filtered and not sent) or (received and not filtered):
        return "conflict"
    if received:
        return "delivered"
    peer = "driver" if filtered else "controller"
    if peer not in seen:
        return peer
    p = seen[peer]
    if not p:
        return "unresolved"
    if p["config"] != p["actual"] or p["format"] != p["wire"]:
        return "conflict"
    if not filtered and (p["enabled"] == "True") != sent:
        return "conflict"
    if not sent:
        return "silent"
    if "smoother" not in seen:
        return "smoother"
    m = seen["smoother"]
    if not m:
        return "unresolved"
    port = "tx" if filtered else "rx"
    side = "output" if filtered else "input"
    if m[port] != m["actual_" + port] or m["format"] != m["wire_" + port]:
        return "conflict"
    topic = p["actual"] != m["actual_" + port]
    kind = p["wire"] != m["wire_" + port]
    if p["matched"] not in ("0", "1"):
        return "unresolved"
    if (p["matched"] == "1") == (topic or kind):
        return "conflict"
    if topic and kind:
        return "unresolved"
    if topic or kind:
        return side + ("_topic" if topic else "_type")
    if filtered:
        return "unresolved"
    if "supervisor" not in seen:
        return "supervisor"
    state = seen["supervisor"]
    if not state:
        return "unresolved"
    if (state["activate"] == "True") != (state["state"] == "active"):
        return "conflict"
    return "inactive" if state["state"] == "inactive" else "unresolved"


def action(choice, context):
    if choice in {t.name for t in context.tools}:
        return Inspect(kind="inspect", tool=choice, arguments=context.scope)
    if choice not in FINDINGS:
        raise ValueError("Invalid action")
    refs = tuple(
        Citation(call_id=r.call_id, evidence_ids=r.result.evidence_ids) for r in context.receipts
    )
    if choice in GAPS:
        return Collect(kind="collect", need=choice, citations=refs)
    return Submit(kind="submit", verdict=choice, citations=refs)


class Rules(ScriptedModel):
    def __init__(self, fixed=False):
        self.fixed = fixed
        self.model_id = "chain_fixed" if fixed else "chain_adaptive"

    def select(self, context):
        if self.fixed and context.tools:
            return action(context.tools[0].name, context)
        return action(resolve(observed(context.receipts)), context)


def investigate(snapshot, model):
    facts = project(snapshot)
    origin = digest("chain/1", snapshot)
    scope = Scope(recording_id=origin, start_ns="0", end_ns="1")

    def read(name):
        values = facts.get(name, {})
        return Result(
            status="ok" if values else "no_data",
            facts=tuple(Fact(name=k, value=str(v)) for k, v in sorted(values.items())),
            evidence_ids=(digest(origin, name, values),),
        )

    def tool(name):
        return Tool(ToolSpec(name=name), lambda _: read(name))

    def verify(proposal, receipts):
        if any(r.result != read(r.tool) for r in receipts):
            return Rejection(code="invalid_evidence")
        token = proposal.need if isinstance(proposal, Collect) else proposal.verdict
        if token not in FINDINGS or (token in GAPS) != isinstance(proposal, Collect):
            return Rejection(code="invalid_result")
        return token

    if model.accounting != "offline_bytes":
        raise ValueError("Offline investigation only")
    trace, claim = Run(
        run_id=digest(origin, model.model_id)[:32],
        scope=scope,
        model=model,
        registry=Registry(
            tuple(tool(k) for k in TOOLS), eligible=lambda name, rs: all(r.tool != name for r in rs)
        ),
        allow=lambda name, s: s == scope and name in TOOLS,
        verify=verify,
        limits=Limits(steps=6, tools=5, output_tokens=1536, cost_microcny=0),
    ).run()
    seen = observed(trace.receipts)
    return dict(
        status=trace.status,
        reason=trace.reason,
        claim=claim,
        order=list(seen),
        observed=seen,
        origin=origin,
        references={r.tool: r.result.evidence_ids[0] for r in trace.receipts},
        attempts=trace.metrics.attempts,
        rejected=trace.metrics.rejected,
        elapsed_ms=trace.metrics.elapsed_ms,
    )

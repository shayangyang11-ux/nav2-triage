"""Matched two-probe budgets. Scoring labels never participate in planning or verification."""

import ast
from collections import Counter, defaultdict
from functools import cache
from itertools import combinations

from evals.probe_fixtures import CASES, LIMIT, NOW, SAMPLES, public_source
from evals.probe_protocol import OUTPUT, RESERVE, Choice, translate
from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.application.experiments.contracts import TimingInput
from nav2_triage.application.stop_inquiry import digest
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.incident import Window
from nav2_triage.harness.events import Limits
from nav2_triage.harness.loop import Run
from nav2_triage.harness.policy import Registry, Tool
from nav2_triage.harness.protocol import Collect, Fact, Rejection, Result, Scope, Submit, ToolSpec

NS = 1_000_000
BOUNDS = Limits(
    steps=3,
    tools=2,
    output_tokens=OUTPUT,
    wall_ms=100000,
    model_ms=30000,
    cost_microcny=3 * RESERVE,
)


def conclusion(sample, published):
    required = NOW - sample.stamp > LIMIT
    actual = NOW - published > LIMIT
    if actual == required:
        return "no_flip"
    return "false_stop" if actual else "missed_stop"


class Bench:
    def __init__(self, runner):
        self.runner = runner
        self.engine = runner.engine()
        if not self.engine.sandbox:
            raise ValueError("Expected isolated timing worker")
        self.clock = cache(self._clock)

    def _clock(self, arrival, stamp):
        data = TimingInput(
            window=Window(start_ns=str(NOW * NS), end_ns=str(NOW * NS + 1)),
            tick_ms=10,
            timeout_ns=str(LIMIT * NS),
            scans=((str(arrival * NS), str(stamp * NS)),),
        )
        result = self.runner.execute(data, lambda: False, expected=self.engine)
        if (
            result is None
            or not result.matches(data)
            or result.stale_ticks != int(NOW - stamp > LIMIT)
        ):
            raise ValueError("Timing experiment failed verification")
        return fingerprint(result)

    def measure(self, case, key):
        sample = SAMPLES[key]
        published, _ = case.function(sample, case.options)
        evidence = digest(
            "probe/v1",
            case.key,
            key,
            published,
            fingerprint(self.engine),
            self.clock(sample.arrival, sample.stamp),
            self.clock(sample.arrival, published),
        )
        return Result(
            status="ok",
            facts=(Fact(name="published_ms", value=str(published)),),
            evidence_ids=(evidence,),
        )

    def run(self, index, model):
        case = CASES[index]
        scope = Scope(
            recording_id=case.key,
            start_ns=str(min(s.arrival for s in SAMPLES.values()) * NS),
            end_ns=str(NOW * NS + 1),
        )

        def tool(name):
            return Tool(ToolSpec(name=name), lambda scope: self.measure(case, name))

        def verify(action, receipts):
            if len({r.tool for r in receipts}) != 2 or any(
                r.result != self.measure(case, r.tool) for r in receipts
            ):
                return Rejection(code="missing_experiment")
            observed = {
                conclusion(SAMPLES[r.tool], int(r.result.get("published_ms"))) for r in receipts
            }
            changes = observed - {"no_flip"}
            if not changes and isinstance(action, Collect) and action.need == "more_coverage":
                return "no_flip"
            if isinstance(action, Submit) and changes == {action.verdict}:
                return action.verdict
            return Rejection(code="unsupported_claim")

        trace, decision = Run(
            run_id=digest(case.key, model.model_id)[:32],
            scope=scope,
            model=model,
            limits=BOUNDS
            if model.accounting == "provider_tokens"
            else BOUNDS.model_copy(update={"output_tokens": 1024}),
            registry=Registry(
                tuple(tool(name) for name in SAMPLES),
                eligible=lambda name, prior: len(prior) < 2 and all(r.tool != name for r in prior),
            ),
            allow=lambda name, s: s == scope and name in SAMPLES,
            verify=verify,
        ).run()
        return trace, decision

    def oracle(self, index):
        case = CASES[index]
        values = {name: int(self.measure(case, name).get("published_ms")) for name in SAMPLES}
        outcomes = {name: conclusion(SAMPLES[name], value) for name, value in values.items()}
        witness = {k: v for k, v in outcomes.items() if v != "no_flip"}
        if witness != ({case.witness: case.expected} if case.witness else {}):
            raise ValueError("Fixture labels disagree with exhaustive replay")
        return dict(
            code=public_source(case),
            published_ms=values,
            expected=case.expected,
            line=case.line,
            witness=case.witness,
        )


def source_order(source):
    """Simple static baseline: index conditional assignments to the returned timestamp."""
    tree = ast.parse(source)
    output = next(n for n in ast.walk(tree) if isinstance(n, ast.Return)).value.elts[0].id
    lines = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        flags = [
            a.attr
            for a in ast.walk(node.test)
            if isinstance(a, ast.Attribute)
            and isinstance(a.value, ast.Name)
            and a.value.id == "packet"
            and a.attr in SAMPLES
        ]
        for n in node.body:
            if isinstance(n, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == output for t in n.targets
            ):
                for key in flags or ["edge"]:
                    lines[key] = n.lineno
    return list(dict.fromkeys([*lines, "edge", "late"]))[:2], lines


class Baseline(ScriptedModel):
    """Pick samples statically but infer the verdict from actual receipts only."""

    def __init__(self, source, policy):
        if policy not in ("fixed", "ast"):
            raise ValueError("Invalid baseline")
        keys, self.lines = source_order(source)
        self.keys = ["batch", "retry"] if policy == "fixed" else keys
        self.model_id = policy + "_probe_v1"
        self.line_count = len(source.splitlines())
        self.choices = []

    def select(self, context):
        observed, line = "no_flip", 0
        for r in context.receipts:
            change = conclusion(SAMPLES[r.tool], int(r.result.get("published_ms")))
            if change != "no_flip":
                observed, line = change, self.lines[r.tool]
        final = len(context.receipts) == 2
        choice = Choice(
            action="report" if final else self.keys[len(context.receipts)],
            hypothesis=observed,
            line=line,
            refs=[1, 2] if final else [],
        )
        self.choices.append(choice)
        return translate(choice, context, self.line_count)


def result(bench, index, model):
    trace, decision = bench.run(index, model)
    case = CASES[index]
    choices = model.choices
    facts = [
        dict(
            probe=r.tool,
            published_ms=int(r.result.get("published_ms")),
            evidence_id=r.result.evidence_ids[0],
        )
        for r in trace.receipts
    ]
    match = bool(decision and decision == case.expected)
    line_match = bool(match and choices[-1].line == case.line)
    return dict(
        status=trace.status,
        reason=trace.reason,
        decision=decision,
        actions=[c.model_dump(mode="json") for c in choices],
        measurements=facts,
        first_hit=bool(case.witness and facts and facts[0]["probe"] == case.witness),
        witness_found=any(r["probe"] == case.witness for r in facts),
        false_alarm_proposed=bool(
            case.witness is None
            and choices
            and choices[-1].action == "report"
            and choices[-1].hypothesis != "no_flip"
        ),
        match=match,
        line_match=line_match,
        accepted=trace.accepted.model_dump(mode="json") if trace.accepted else None,
        attempts=trace.metrics.attempts,
        usage_known=trace.metrics.usage_known,
        usage=trace.metrics.usage.model_dump(),
        rejections=trace.metrics.rejected,
        returned_models=[e.returned_model for e in trace.events if e.returned_model],
    )


def summary(rows):
    return dict(
        completed=sum(r["status"] == "completed" for r in rows),
        first=sum(r["first_hit"] for r in rows),
        found=sum(r["witness_found"] for r in rows),
        diagnosis=sum(r["match"] for r in rows),
        located=sum(bool(r["line_match"] and r["decision"] != "no_flip") for r in rows),
        false_alarm_proposals=sum(r["false_alarm_proposed"] for r in rows),
        turns=sum(r["attempts"] for r in rows),
        estimated_microcny=sum(r["usage"].get("cost_microcny", 0) for r in rows),
        unmetered=sum(not r["usage_known"] for r in rows),
    )


def fixed_pairs():
    return [
        dict(pair=pair, coverage=sum(c.witness in pair for c in CASES))
        for pair in combinations(SAMPLES, 2)
    ]


def first_probe_ceiling():
    """One deterministic first pick per distinct visible snippet, without case history."""
    groups = defaultdict(Counter)
    for case in CASES:
        if case.witness:
            groups[public_source(case)][case.witness] += 1
    return sum(max(counts.values()) for counts in groups.values())

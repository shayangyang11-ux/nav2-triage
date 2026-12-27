"""Paired, offline policy and scheduling experiments on a frozen set of public inputs."""

import hashlib
import json
from collections import Counter
from math import ceil
from pathlib import Path
from time import perf_counter_ns

from nav2_triage.adapters.models.scripted import ScriptedModel, choose
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.investigate import Investigator
from nav2_triage.application.preflight import preflight
from nav2_triage.application.report import build_report
from nav2_triage.application.tool_audit import audit_tools
from nav2_triage.application.tools import Checks
from nav2_triage.diagnostics.baseline import diagnose
from nav2_triage.domain.verdict import Rules

from .planning import EXPECTED


class FixedOrder(ScriptedModel):
    """Retain the pre-D conditionals, but ignore the host's recommendations."""

    model_id = "scripted_fixed_v1"

    def select(self, context):
        return choose(context.model_copy(update={"guidance": None}))


def _percentiles(values):
    data = sorted(v for v in values if v is not None)

    def percentile(q):
        return data[ceil(len(data) * q) - 1] if data else None

    return {"n": len(data), "p50_us": percentile(0.5), "p95_us": percentile(0.95)}


def _policy(path, model, expected_input, baseline, preferred, purpose, topic):
    service = Investigator(McapReader(), model)
    snapshot = preflight(path, service.reader)
    if snapshot.input_sha256 != expected_input:
        raise ValueError("Input drift")
    t0 = perf_counter_ns()
    run = service.run_snapshot(snapshot)
    elapsed = (perf_counter_ns() - t0) // 1000
    report = build_report(path, service, archived=run)
    plan = report.capture_plan
    ledger = report.runtime
    capture_ok = (
        plan is None
        if not purpose
        else bool(plan and plan.purpose == purpose and topic in {s.topic for s in plan.streams})
    )
    checked = [r.tool for r in run.trace.receipts if not r.cached_from]
    correct = bool(
        run.decision == baseline and capture_ok and (not preferred or checked[-1:] == [preferred])
    )
    return dict(
        outcome=ledger.outcome,
        reason=ledger.reason,
        correct=correct,
        capture_ok=capture_ok,
        run_id=run.trace.run_id,
        elapsed_us=elapsed,
        executions=run.trace.metrics.executions,
        attempts=run.trace.metrics.attempts,
        checks=checked,
        ledger=ledger.model_dump(mode="json"),
        hashes={
            r.tool: hashlib.sha256(r.result.model_dump_json().encode()).hexdigest()
            for r in run.trace.receipts
        },
    )


def _reuse(snap, reverse):
    """Both arms pay for the initial motion check. Time only the next two callbacks."""
    rules = Rules()
    values = {}
    timing = {}
    for shared in (True, False) if reverse else (False, True):
        base = Checks(snap, rules)
        base.motion()
        nav, obs = (base, base) if shared else (Checks(snap, rules), Checks(snap, rules))
        start = perf_counter_ns()
        values[shared] = (nav.navigation(), obs.observation())
        timing["shared_us" if shared else "fresh_us"] = (perf_counter_ns() - start) // 1000
    return dict(**timing, equal=values[True] == values[False])


def _summary(rows, key):
    results = [r[key] for r in rows]
    counts = Counter(r["outcome"] for r in results)
    return dict(
        total=len(results),
        correct=sum(r["correct"] for r in results),
        submitted=counts["submitted"],
        collected=counts["collected"],
        failures=counts["failed"],
        refusals=counts["refused"],
        cancelled=counts["cancelled"],
        executions=sum(r.get("executions", 0) for r in results),
        timing=_percentiles(r.get("elapsed_us") for r in results),
    )


def compare_runtime(root: Path, repeats: int = 3) -> dict:
    if not 1 <= repeats <= 10:
        raise ValueError("Use 1 to 10 repeats")
    folder = root / "runtime"
    folder.mkdir()
    examples = Path(__file__).resolve().parents[1] / "examples"
    rows = []
    for index, (name, preferred, purpose, topic) in enumerate(EXPECTED):
        path = examples / (name.replace("followups/", "investigation/") + ".json")
        snap = preflight(path, McapReader())
        start = perf_counter_ns()
        baseline = diagnose(snap).decision
        rules_us = (perf_counter_ns() - start) // 1000
        for rep in range(repeats):
            reverse = (index + rep) % 2
            row = dict(
                name=name,
                repeat=rep + 1,
                input_sha256=snap.input_sha256,
                baseline=baseline.model_dump(mode="json"),
                rules_us=rules_us if rep == 0 else None,
                reuse=_reuse(snap, reverse),
            )
            strategies = [("fixed", FixedOrder()), ("guided", ScriptedModel())]
            for key, model in strategies[::-1] if reverse else strategies:
                try:
                    row[key] = _policy(
                        path, model, snap.input_sha256, baseline, preferred, purpose, topic
                    )
                except Exception as exc:
                    row[key] = dict(outcome="failed", reason=type(exc).__name__, correct=False)
            for workers in (2, 1) if reverse else (1, 2):
                try:
                    audit = audit_tools(snap, workers=workers)
                    row[f"audit_{workers}"] = audit.model_dump(mode="json")
                except Exception as exc:
                    row[f"audit_{workers}"] = dict(
                        status="failed", reason=type(exc).__name__, rows=[]
                    )
            left, right = row["audit_1"], row["audit_2"]

            def signature(audit):
                return [(r["tool"], r["query_sha256"], r["result_sha256"]) for r in audit["rows"]]

            row["equivalent"] = bool(
                left["status"] == right["status"] == "completed"
                and left["rows"]
                and signature(left) == signature(right)
            )
            rows.append(row)
    # Timing is descriptive. Do not select a faster strategy from noisy CI timings.
    result = dict(
        schema_version="runtime-comparison/v1",
        cases=len(EXPECTED),
        repeats=repeats,
        fixed=_summary(rows, "fixed"),
        guided=_summary(rows, "guided"),
        rules=_percentiles(r["rules_us"] for r in rows),
        fresh=_percentiles(r["reuse"]["fresh_us"] for r in rows),
        shared=_percentiles(r["reuse"]["shared_us"] for r in rows),
        serial=_percentiles(r["audit_1"].get("pair_us") for r in rows if r["equivalent"]),
        parallel=_percentiles(r["audit_2"].get("pair_us") for r in rows if r["equivalent"]),
        exhaustive_executions=sum(r["audit_1"].get("executions", 0) for r in rows),
        equivalent=sum(r["equivalent"] for r in rows),
        passed=all(
            r["equivalent"]
            and r["reuse"]["equal"]
            and r["guided"]["correct"]
            and r["fixed"]["outcome"] in ("submitted", "collected")
            for r in rows
        ),
    )
    (folder / "comparison.json").write_text(
        json.dumps({**result, "rows": rows}, indent=2), encoding="utf-8"
    )
    return result

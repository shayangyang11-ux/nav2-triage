"""Verify paired worker histories and separate algorithm misses from late replies."""

from dataclasses import asdict
from typing import Annotated, Literal

from pydantic import Field

from edge.bench import BUDGET, MS
from edge.bench_cases import CASES
from edge.linear import LinearDetector
from edge.sensing import Rules
from evals.edge_gate import RULE_MS
from evals.edge_shadow import dispatch
from evals.edge_timing import Alert, Label, score
from nav2_triage.domain.contracts import Contract

Count = Annotated[int, Field(ge=0, le=2**63 - 1)]
Alias = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,48}$")]
TARGETS = {
    "linux-arm64": ("linux", {"arm64", "aarch64"}),
    "linux-x64": ("linux", {"amd64", "x86_64"}),
    "windows-x64": ("win32", {"amd64", "x86_64"}),
}
LIMITS = {
    "p95_submit_to_reply_ns": 20 * MS,
    "child_peak_bytes": 64 * 1024**2,
    "startup_ns": BUDGET.startup_ms * MS,
    "p95_lag_ns": 10 * MS,
    "cpu_percent_one_core": 25,
}


class Stats(Contract):
    version: Alias
    digest: str
    received: Count
    completed: Count
    accepted: Count
    abandoned: Count
    rejected: Count
    queue_high_water: Count
    latency_samples: Count
    child_cpu_ns: Count | None
    child_peak_bytes: Count | None
    p95_step_ns: Count | None
    p95_submit_to_reply_ns: Count | None
    failure: Alias | None


class Reply(Contract):
    kind: Literal["header_repeated", "arrival_gap"]
    at_ms: Count
    reply_ns: Count


class Trial(Contract):
    case: Alias
    elapsed_ns: Count
    host_cpu_ns: Count
    startup_ns: Count
    p95_lag_ns: Count | None
    stats: Stats
    alerts: list[Reply] | None


class Receipt(Contract):
    schema_version: Literal["edge-bench/v1"]
    package_sha256: str
    python: Alias
    system: Alias
    machine: Alias
    mode: Literal["paced", "burst"]
    budget: dict[str, Count]
    runs: dict[str, list[Trial]]


def observation(case, alerts):
    labels = [Label(case.kind, case.start_ms, case.end_ms)] if case.kind else []
    result = score(labels, alerts, 0, case.length_ms, pre_ms=1000, post_ms=1000)
    delay = result.events[0].delay_ms if labels else None
    return {
        "delay_ms": delay,
        "miss": bool(labels and delay is None),
        "false_alarms": [asdict(a) for a in result.false_alarms],
    }


def check(case, trial, model, paced):
    s = trial.stats
    stream = case.stream()
    if (
        trial.case != case.name
        or s.version != model.version
        or s.digest != model.digest
        or s.received != len(stream)
        or s.accepted + s.rejected != s.received
        or s.completed + s.abandoned != s.accepted
        or s.latency_samples != s.completed
        or s.queue_high_water > min(s.accepted, BUDGET.queue_size)
        or paced != (trial.p95_lag_ns is not None)
        or (paced and trial.elapsed_ns < stream[-1].at_ms * MS)
        or not trial.elapsed_ns
    ):
        raise ValueError("Trial identity, timing or accounting mismatch")
    if s.failure is not None:
        if trial.alerts is not None:
            raise ValueError("Failed worker cannot supply alerts")
        return {"issues": ["worker_failure"], "failure": s.failure, "score": None, "metrics": {}}
    if (
        s.completed != s.received
        or not s.queue_high_water
        or trial.alerts is None
        or s.child_cpu_ns is None
        or s.p95_step_ns is None
        or s.p95_submit_to_reply_ns is None
        or s.p95_step_ns > s.p95_submit_to_reply_ns
    ):
        raise ValueError("Incomplete successful trial")
    predicted = dispatch(LinearDetector(model), stream)
    actual = [Alert(a.kind, a.at_ms) for a in trial.alerts]
    previous = 0
    for item in trial.alerts:
        if not previous <= item.reply_ns <= trial.elapsed_ns or (
            paced and item.reply_ns < item.at_ms * MS
        ):
            raise ValueError("Invalid worker receipt time")
        previous = item.reply_ns
    if actual != predicted:
        return {"issues": ["divergence"], "failure": None, "score": None, "metrics": {}}
    result = observation(case, actual)
    delay = result["delay_ms"]
    reply = None
    if delay is not None and paced:
        match = next(
            a for a in trial.alerts if a.kind == case.kind and a.at_ms == case.start_ms + delay
        )
        reply = match.reply_ns - case.start_ms * MS
    result["reply_delay_ns"] = reply
    metrics = {
        "startup_ns": trial.startup_ns,
        "child_peak_bytes": s.child_peak_bytes,
        "p95_submit_to_reply_ns": s.p95_submit_to_reply_ns,
        "p95_step_ns": s.p95_step_ns,
        "p95_lag_ns": trial.p95_lag_ns,
        "queue_peak": s.queue_high_water,
        "cpu_percent_one_core": (s.child_cpu_ns + trial.host_cpu_ns) * 100 / trial.elapsed_ns,
    }
    issues = []
    if result["miss"]:
        issues.append("miss")
    if result["false_alarms"]:
        issues.append("false_alarm")
    if reply is not None and reply >= (case.end_ms - case.start_ms) * MS:
        issues.append("late_reply")
    if paced:
        for name, maximum in LIMITS.items():
            if metrics[name] is None or metrics[name] > maximum:
                issues.append(name)
    return {"issues": issues, "failure": None, "score": result, "metrics": metrics}


def summarize(rows, name, blockers):
    runs = [row["models"][name] for row in rows]
    issues = sorted(set(blockers).union(*(r["issues"] for r in runs)))
    scores = [r["score"] for r in runs if r["score"] is not None]
    valid = len(scores) == len(rows)
    return {
        "status": "blocked" if issues else "bench_pass",
        "issues": issues,
        "logical_hits": sum(s["delay_ms"] is not None for s in scores) if valid else None,
        "late_replies": sum("late_reply" in r["issues"] for r in runs) if valid else None,
        "false_alarms": sum(len(s["false_alarms"]) for s in scores) if valid else None,
        "worst": {
            k: max((r["metrics"][k] for r in runs if r["metrics"].get(k) is not None), default=None)
            for k in (*LIMITS, "p95_step_ns", "queue_peak")
        },
    }


def assess(data, package_digest, models, target):
    receipt = Receipt.model_validate(data)
    if (
        receipt.package_sha256 != package_digest
        or receipt.budget != asdict(BUDGET)
        or set(receipt.runs) != set(models)
        or any(len(rs) != len(CASES) for rs in receipt.runs.values())
    ):
        raise ValueError("Package, trial set or runtime configuration mismatch")
    system, machines = TARGETS[target]
    paced = receipt.mode == "paced"
    blockers = []
    if receipt.system != system or receipt.machine.lower() not in machines:
        blockers.append("wrong_target")
    if not paced:
        blockers.append("unpaced")
    rows = []
    for i, case in enumerate(CASES):
        stream = case.stream()
        rows.append(
            {
                "case": asdict(case),
                "ticks": len(stream),
                "rules": {
                    name: observation(case, dispatch(Rules(RULE_MS, timeout), stream))
                    for name, timeout in (("fixed", RULE_MS), ("calibrated", 4 * case.period_ms))
                },
                "models": {k: check(case, receipt.runs[k][i], m, paced) for k, m in models.items()},
            }
        )
    return {
        "schema_version": "edge-bench-assessment/v1",
        "package_sha256": package_digest,
        "target": target,
        "platform": [receipt.system, receipt.machine, receipt.python],
        "mode": receipt.mode,
        "models": {k: {"sha256": m.digest, "version": m.version} for k, m in models.items()},
        "scope": "synthetic_timing_only",
        "limits": LIMITS,
        "event_count": sum(bool(c.kind) for c in CASES),
        "summary": {name: summarize(rows, name, blockers) for name in models},
        "rows": rows,
    }

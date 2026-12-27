"""Offline D01 reference sweep. Alternative sixth checks cannot be submitted together."""

import hashlib
from time import perf_counter_ns
from typing import Literal

from nav2_triage.application.tools import Checks, cache_scope, snapshot_scope
from nav2_triage.diagnostics.capabilities import FOLLOWUPS
from nav2_triage.domain.evidence import Digest, Preflight, RunId
from nav2_triage.domain.incident import Contract
from nav2_triage.domain.verdict import Rules
from nav2_triage.harness.batch import Measurement, run_batch
from nav2_triage.harness.budget import Budget
from nav2_triage.harness.events import Limits
from nav2_triage.harness.policy import Authorize, Halt, query_key
from nav2_triage.harness.protocol import Cancelled, Inspect, Receipt, Scope


class AuditRow(Contract):
    tool: str
    alternative: bool
    duration_us: int
    query_sha256: Digest
    result_sha256: Digest


class ToolAudit(Contract):
    schema_version: Literal["tool-audit/v1"] = "tool-audit/v1"
    run_id: RunId
    input_sha256: Digest
    workers: Literal[1, 2]
    status: Literal["completed", "failed", "cancelled"]
    reason: str
    elapsed_us: int
    pair_us: int | None
    executions: int
    rows: tuple[AuditRow, ...]


def audit_tools(
    snapshot: Preflight,
    *,
    workers: Literal[1, 2] = 1,
    allow: Authorize | None = None,
    cancelled: Cancelled = lambda: False,
    limits: Limits | None = None,
) -> ToolAudit:
    """One prefix, distinct single-check branches. Each branch inherits prefix spend and time."""
    start = perf_counter_ns()
    rules = Rules()
    registry = Checks(snapshot, rules).registry()
    scope = snapshot_scope(snapshot)
    limits = limits or Limits()
    budget = Budget(limits, perf_counter_ns, cancelled)
    budget.start = start
    specs = {s.name: s for s in registry.specs}
    prior: tuple[Receipt, ...] = ()
    rows: list[AuditRow] = []
    pair_us = None
    alternatives = 0

    def authorized(name: str, target: Scope) -> bool:
        return target == scope and name in specs and (allow is None or allow(name, target))

    def commit(item: Measurement, *, alternative: bool = False) -> None:
        nonlocal prior
        action = Inspect(kind="inspect", tool=item.tool, arguments=scope)
        key = query_key(action, specs[item.tool], cache_scope(rules))
        rows.append(
            AuditRow(
                tool=item.tool,
                alternative=alternative,
                duration_us=item.duration_us,
                query_sha256=key,
                result_sha256=hashlib.sha256(item.result.model_dump_json().encode()).hexdigest(),
            )
        )
        if not alternative:
            prior += (
                Receipt(
                    call_id=f"{snapshot.run_id}:{len(prior) + 1}:0",
                    tool=item.tool,
                    query_sha256=key,
                    result=item.result,
                    elapsed_ms=item.duration_us // 1000,
                ),
            )

    status: Literal["completed", "failed", "cancelled"] = "completed"
    reason = "checked"
    try:
        for name in ("inspect_recording", "inspect_clock", "trace_velocity_chain"):
            item = run_batch(registry, scope, prior, (name,), authorized, budget)[0]
            commit(item)
            if name == "inspect_clock" and item.result.get("comparable") != "yes":
                reason = "clock_blocked"
                break
        else:
            pair = tuple(n for n in ("inspect_navigation", "inspect_observation") if n in specs)
            if pair:
                t0 = perf_counter_ns()
                results = run_batch(
                    registry, scope, prior, pair, authorized, budget, workers=workers
                )
                if len(pair) == 2:
                    pair_us = (perf_counter_ns() - t0) // 1000
                for item in results:
                    commit(item)
            # All branches are local and read-only. There is no accepted action or publication.
            for spec in registry.available(scope, prior, authorized):
                if spec.name not in FOLLOWUPS:
                    continue
                branch = Budget(limits, perf_counter_ns, cancelled)
                branch.start = start
                branch.executions = budget.executions
                try:
                    item = run_batch(registry, scope, prior, (spec.name,), authorized, branch)[0]
                finally:
                    alternatives += branch.executions - budget.executions
                commit(item, alternative=True)
        budget.remaining()
        if any(not authorized(row.tool, scope) for row in rows):
            raise Halt("permission_revoked")
    except Halt as exc:
        status = "cancelled" if exc.code == "cancelled" else "failed"
        reason = exc.code
        rows.clear()
    return ToolAudit(
        run_id=snapshot.run_id,
        input_sha256=snapshot.input_sha256,
        workers=workers,
        status=status,
        reason=reason,
        elapsed_us=(perf_counter_ns() - start) // 1000,
        pair_us=pair_us,
        executions=budget.executions + alternatives,
        rows=tuple(rows),
    )

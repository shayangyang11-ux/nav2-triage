"""Fixed evidence and limits, independent timing, no cloud requests."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.investigate import Investigator
from nav2_triage.application.preflight import preflight
from nav2_triage.application.report import Report, build_report
from nav2_triage.application.tool_audit import audit_tools
from nav2_triage.application.tools import Checks, cache_scope, snapshot_scope
from nav2_triage.diagnostics.velocity_chain import trace_velocity_chain
from nav2_triage.domain.verdict import Rules
from nav2_triage.harness.events import Limits
from nav2_triage.harness.executor import supervise
from nav2_triage.harness.policy import query_key
from nav2_triage.harness.protocol import Inspect, ToolSpec
from nav2_triage.interfaces.cli import execute

P = Path(__file__).resolve().parents[2] / "examples/transforms/covered.json"
READER = McapReader()
SERVICE = Investigator(READER, ScriptedModel())


def test_scope_and_resumption():
    snap = preflight(P, READER)
    scope = snapshot_scope(snap)
    a = Inspect(kind="inspect", tool="inspect_clock", arguments=scope)
    spec = ToolSpec(name=a.tool)
    ns = cache_scope(Rules())
    assert (
        len(
            {
                query_key(a, spec, ns),
                query_key(a, spec, None),
                query_key(a, spec, cache_scope(Rules(max_gap_ns="1234"))),
                query_key(a, spec, ns.model_copy(update={"plugin_version": "2"})),
                query_key(a, spec.model_copy(update={"timeout_ms": 23}), ns),
                query_key(
                    a.model_copy(update={"arguments": scope.model_copy(update={"start_ns": "1"})}),
                    spec,
                    ns,
                ),
            }
        )
        == 6
    )
    states = []
    SERVICE.run_snapshot(snap, persist=states.append)
    bad = states[0].model_copy(
        update={"cache_scope": ns.model_copy(update={"plugin_version": "2"})}
    )
    with pytest.raises(ValueError, match="Run context changed"):
        SERVICE.run_snapshot(snap, checkpoint=bad)


def test_resume_checks_latest_evidence_before_next_model_call():
    snap = preflight(P, READER)
    states = []
    SERVICE.run_snapshot(snap, persist=states.append)
    checkpoint = next(j for j in states if j.receipts)
    receipt = checkpoint.receipts[0]
    result = receipt.result.model_copy(update={"evidence_ids": ("0" * 64,)})
    bad = checkpoint.model_copy(
        update={"receipts": (receipt.model_copy(update={"result": result}),)}
    )
    with patch.object(ScriptedModel, "respond") as respond:
        with pytest.raises(ValueError, match="foreign evidence"):
            SERVICE.run_snapshot(snap, checkpoint=bad)
        respond.assert_not_called()


def test_resume_preserves_non_default_tool_allowance():
    snap = preflight(P, READER)
    states = []
    limits = Limits(tools=1)
    SERVICE.run_snapshot(snap, limits=limits, persist=states.append)
    checkpoint = next(j for j in states if j.receipts)
    resumed = SERVICE.run_snapshot(snap, checkpoint=checkpoint)
    assert resumed.trace.limits == limits and resumed.trace.metrics.executions == 1
    with pytest.raises(ValueError, match="Run context changed"):
        SERVICE.run_snapshot(snap, checkpoint=checkpoint, limits=Limits())


def test_revoke_prior_evidence_during_next_tool_checkpoint_blocks_handler():
    snap = preflight(P, READER)
    revoked = set()

    def persist(journal):
        if journal.events[-1].kind == "intent" and journal.receipts:
            revoked.add(journal.receipts[0].tool)

    with patch("nav2_triage.harness.loop.supervise", wraps=supervise) as dispatch:
        outcome = SERVICE.run_snapshot(
            snap, persist=persist, allow=lambda name, scope: name not in revoked
        )
    assert revoked and outcome.trace.reason == "permission_revoked"
    assert sum(call.args[-1] == "tool" for call in dispatch.call_args_list) == 1
    assert len(outcome.trace.receipts) == 1


def test_computation_reused_only_inside_frozen_registry():
    snap = preflight(P, READER)
    with patch(
        "nav2_triage.application.tools.trace_velocity_chain", wraps=trace_velocity_chain
    ) as fn:
        for count in (1, 2):
            checks = Checks(snap, Rules())
            checks.motion()
            checks.observation()
            checks.navigation()
            checks.tf_chain()
            assert fn.call_count == count


def test_audit_and_policy_are_separate():
    snapshot = preflight(P, READER)
    a, b = [audit_tools(snapshot, workers=n) for n in (1, 2)]
    assert a.executions == b.executions == 8
    assert [r.result_sha256 for r in a.rows] == [r.result_sha256 for r in b.rows]
    assert sum(r.alternative for r in a.rows) == 3
    assert SERVICE.run_snapshot(snapshot).trace.metrics.executions == 6
    denied = audit_tools(snapshot, workers=2, limits=Limits(tools=4))
    assert not denied.rows and denied.reason == "tool_limit" and denied.executions == 3


def test_runtime_ledger_cli_and_tamper(tmp_path, capsys):
    report = build_report(P, SERVICE)
    path = tmp_path / "report.json"
    path.write_text(report.model_dump_json(), encoding="utf-8")
    assert execute(["runtime", str(path), "--json"], READER) == 0
    assert json.loads(capsys.readouterr().out) == report.runtime.model_dump(mode="json")
    rows = report.runtime.steps
    assert rows[5].ranked[0] == rows[5].selected == "inspect_tf_chain"
    assert sum(r.executions for r in rows) == 6
    assert sum(r.input_units for r in rows) == report.investigation.trace.metrics.usage.input_tokens
    assert rows[-1].tool_us is None and rows[-1].selected == "submit"
    raw = report.model_dump(mode="json")
    raw["runtime"]["steps"][4]["cost_microcny"] = 1
    with pytest.raises(ValidationError, match="ledger"):
        Report.model_validate_json(json.dumps(raw))

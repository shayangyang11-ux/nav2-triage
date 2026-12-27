"""Replay, least privilege and capture instructions for a guided investigation."""

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from nav2_triage.adapters.models.scripted import ScriptedModel, choose
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.history import check_policy
from nav2_triage.application.investigate import Investigator, Limits
from nav2_triage.application.planning import validate_guidance
from nav2_triage.application.preflight import preflight
from nav2_triage.application.report import Report, build_report
from nav2_triage.harness.protocol import NotSent

ROOT = Path(__file__).resolve().parents[2]
FILE = ROOT / "examples/transforms/covered.json"
SERVICE = Investigator(McapReader(), ScriptedModel())


def test_only_committed_observations_can_change_the_next_decision():
    report = build_report(FILE, SERVICE)
    trace = report.investigation.trace
    check_policy(trace, choose)
    states = [e.guidance for e in trace.events if e.kind == "request"]
    assert [g.tools_left for g in states] == [6, 5, 4, 3, 2, 1, 0]
    assert [g.steps_left for g in states] == [8, 7, 6, 5, 4, 3, 2]
    assert all(c.signal == "not_checked" for c in states[3].candidates)
    assert states[3].options[0].tool == "inspect_observation"
    assert states[4].candidates[0].signal == "fresh"
    assert states[4].candidates[0].references == (4,)
    assert [o.tool for o in states[5].options] == [
        "inspect_tf_chain",
        "inspect_tf_log",
        "inspect_scan_history",
    ]
    assert states[5].candidates[-1].references == ()
    assert states[6].candidates[-1].references == (6,)
    assert states[6].candidates[-1].signal == "tf_covered"
    assert not states[6].options
    for e in trace.events:
        if e.guidance and e.step == 6:
            fake = e.guidance.model_copy(update={"options": tuple(reversed(e.guidance.options))})
            events = tuple(
                x.model_copy(update={"guidance": fake}) if x == e else x for x in trace.events
            )
            with pytest.raises(ValueError, match="committed"):
                validate_guidance(trace.model_copy(update={"events": events}))


def test_permission_narrowing_changes_selection_without_adding_access():
    run = SERVICE.investigate(FILE, allow=lambda name, scope: name != "inspect_tf_chain")
    report = build_report(FILE, SERVICE, archived=run)
    assert run.trace.receipts[-1].tool == "inspect_tf_log"
    assert all(
        o.tool != "inspect_tf_chain"
        for e in run.trace.events
        if e.guidance
        for o in e.guidance.options
    )
    assert report.capture_plan.purpose == "tf_query"
    assert report.transform_review is None


@pytest.mark.parametrize(
    ("limits", "reason"), [(Limits(steps=6), "step_limit"), (Limits(tools=5), "tool_limit")]
)
def test_no_spend_when_mandatory_followup_cannot_fit(limits, reason):
    run = SERVICE.investigate(FILE, limits=limits)
    assert run.trace.reason == reason and run.trace.metrics.attempts == 5
    assert run.decision is None
    assert build_report(FILE, SERVICE, archived=run).capture_plan is None


def test_recovery_preserves_request_and_retry_accounting():
    class Retry(ScriptedModel):
        once = True

        def respond(self, context, *, timeout_ms):
            if self.once:
                self.once = False
                raise NotSent()
            return super().respond(context, timeout_ms=timeout_ms)

    saved = []
    snap = preflight(FILE, SERVICE.reader)
    run = Investigator(SERVICE.reader, Retry()).run_snapshot(snap, persist=saved.append)
    requests = [e for e in run.trace.events if e.kind == "request"]
    assert requests[0].guidance == requests[1].guidance
    checkpoint = next(j for j in saved if len(j.receipts) == 5 and j.events[-1].kind == "receipt")
    resumed = SERVICE.run_snapshot(snap, checkpoint=checkpoint)
    assert resumed.trace.receipts[:5] == checkpoint.receipts
    assert resumed.trace.metrics.executions == 6
    check_policy(resumed.trace, choose)
    assert resumed.decision == run.decision


def test_handoff_is_bound_to_the_report_and_actual_mapping():
    report = build_report(ROOT / "examples/configuration/multiple.json", SERVICE)
    plan = report.capture_plan
    schema = json.loads((ROOT / "contracts/v1/capture-plan.schema.json").read_bytes())
    Draft202012Validator(schema).validate(plan.model_dump(mode="json"))
    assert plan.streams[-1].topic == "/demo/rear_points" and plan.streams[-1].origin == "parameters"
    assert int(plan.window.start_ns) < int(plan.anchor_ns) < int(plan.window.end_ns)
    assert set(plan.evidence_ids) <= {e.evidence_id for e in report.snapshot.evidence}
    raw = report.model_dump(mode="json")
    raw["capture_plan"]["streams"][-1]["topic"] = "/unrelated"
    with pytest.raises(ValidationError, match="Capture plan"):
        Report.model_validate_json(json.dumps(raw))
    tf = build_report(ROOT / "examples/investigation/tf.json", SERVICE).capture_plan
    assert {s.topic for s in tf.streams if s.origin == "suggested"} == {"/tf", "/tf_static"}
    assert tf.include_startup

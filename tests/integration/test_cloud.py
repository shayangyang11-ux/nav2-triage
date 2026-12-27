"""Protocol fixtures only. Network access, credentials and paid inference are never required."""

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from nav2_triage.adapters.models.cloud import MAX_RESPONSE, PROFILES, CloudModel, gateway, post
from nav2_triage.adapters.models.disclosure import TOOLS
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.cloud import CloudGateway
from nav2_triage.application.comparison import compare
from nav2_triage.application.ports import InputError
from nav2_triage.application.preflight import preflight
from nav2_triage.application.report import Report, cloud_report
from nav2_triage.harness.protocol import ProviderFailure
from nav2_triage.interfaces.cli import execute
from nav2_triage.interfaces.report import render_report

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "examples/incidents"
READER = McapReader()
KEY = "private-token-for-tests"


def envelope(choice, refs=(), model="deepseek-flash"):
    call = {
        "type": "function",
        "function": {
            "name": "decide",
            "arguments": json.dumps({"choice": choice, "references": refs}),
        },
    }
    return {
        "model": model,
        "choices": [
            {
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": "private-response",
                    "tool_calls": [call],
                },
            }
        ],
        "usage": {"prompt_tokens": 300, "completion_tokens": 20, "total_tokens": 320},
    }


def run(transport, case="stale", provider="deepseek", budget=200000):
    p = PROFILES[provider]
    api = CloudGateway(p, lambda: CloudModel(p, KEY, transport))
    snapshot = preflight(CASES / f"{case}.json", READER)
    plan = api.preview(snapshot, budget)
    result, audit = api.execute(snapshot, READER, budget, plan.approval)
    return cloud_report(snapshot, result, audit)


@pytest.mark.parametrize("provider", ["deepseek", "qwen"])
def test_transform_projection(provider):
    sent = []
    checks = (*TOOLS, "inspect_tf_chain")

    def transport(profile, key, body, timeout):
        i = len(sent)
        sent.append(body)
        choice = checks[i] if i < len(checks) else "boundary_localized"
        return json.dumps(
            envelope(choice, list(range(1, 7)) if i == 6 else [], profile.model)
        ).encode()

    report = run(transport, case="../transforms/future", provider=provider)
    before = json.loads(json.loads(sent[-2])["messages"][1]["content"])["guidance"]
    after = json.loads(json.loads(sent[-1])["messages"][1]["content"])["guidance"]
    assert before["ranked_checks"][0] == "inspect_tf_chain"
    assert before["candidates"][-1]["signal"] == "not_checked"
    assert after["candidates"][-1]["references"] == [6]
    assert after["tools_left"] == 0 and not after["ranked_checks"]
    assert b"tf_timing" not in b"".join(sent)
    assert report.transform_review.status == "future_extrapolation"
    assert b"future_extrapolation" in sent[-1]
    for private in (
        b"1994000000",
        b"/tf",
        b"laser",
        b"base_link",
        b"tf_review_sha256",
        b"rotation_xyzw",
    ):
        assert private not in b"".join(sent)


@pytest.mark.parametrize("provider", ["deepseek", "qwen"])
def test_configuration_projection(provider):
    sent = []

    def transport(profile, key, body, timeout):
        step = len(sent)
        sent.append(body)
        choice = TOOLS[step] if step < len(TOOLS) else "review_conflict"
        return json.dumps(
            envelope(choice, list(range(1, 6)) if step == 5 else [], profile.model)
        ).encode()

    report = run(transport, case="../configuration/conflict", provider=provider)
    assert report.diagnosis.decision.reason == "configuration_conflict"
    facts = json.loads(json.loads(sent[-1])["messages"][1]["content"])["receipts"][-1]["facts"]
    assert facts["configuration"] == "conflict"
    for private in (b"/demo", b"FrontStop", b"disabled.yaml", b"front", b"zone_disabled"):
        assert private not in b"".join(sent)


@pytest.mark.parametrize("provider", ["deepseek", "qwen"])
def test_followup_disclosure(provider):
    sent = []
    checks = (*TOOLS, "inspect_tf_log")

    def transport(profile, key, body, timeout):
        req = json.loads(body)
        i = len(sent)
        sent.append(body)
        choices = req["tools"][0]["function"]["parameters"]["properties"]["choice"]["enum"]
        assert ("inspect_tf_log" in choices) == (i == 5)
        choice = checks[i] if i < len(checks) else "boundary_localized"
        refs = list(range(1, 7)) if i == len(checks) else []
        return json.dumps(envelope(choice, refs, profile.model)).encode()

    report = run(transport, case="../investigation/tf", provider=provider)
    assert report.hypotheses[-1].status == "lead"
    assert b"tf_error_nearby" in sent[-1]
    for private in (
        b"/rosout",
        b"collision_monitor",
        b"base_link",
        b"Transform lookup",
        b"1992000000",
    ):
        assert private not in b"".join(sent)


@pytest.mark.parametrize("provider", ["deepseek", "qwen"])
@pytest.mark.parametrize(
    ("case", "final", "checks"),
    [
        ("stale", "mechanism_supported", 5),
        ("protection", "expected_stop", 5),
        ("uncertain", "clock_alignment", 2),
    ],
)
def test_complete_protocol(provider, case, final, checks):
    sent = []

    def transport(profile, key, body, timeout):
        assert key == KEY and 0 < timeout <= 30000 and profile is PROFILES[provider]
        sent.append(body.decode())
        req = json.loads(body)
        assert req["stream"] is False and req["max_tokens"] == 512
        if provider == "deepseek":
            assert req["thinking"] == {"type": "disabled"} and "enable_thinking" not in req
        else:
            assert req["enable_thinking"] is False and "thinking" not in req
        i = len(sent) - 1
        choice = TOOLS[i] if i < checks else final
        offered = req["tools"][0]["function"]["parameters"]["properties"]["choice"]["enum"]
        assert choice in offered and not set(TOOLS[:i]).intersection(offered)
        assert len(json.loads(req["messages"][1]["content"])["receipts"]) == i
        return json.dumps(
            envelope(choice, list(range(1, i + 1)) if i == checks else [], profile.model)
        ).encode()

    report = run(transport, case, provider)
    trace = report.investigation.trace
    assert trace.status == "completed" and len(sent) == checks + 1
    assert trace.metrics.usage.cost_microcny == 760 * len(sent)
    assert trace.metrics.usage_known and trace.accounting == "provider_tokens"
    assert all(
        e.returned_model == PROFILES[provider].model for e in trace.events if e.kind == "response"
    )
    assert report.rule_fallback is None
    assert (trace.accepted.need if checks == 2 else trace.accepted.verdict) == final
    for forbidden in [
        KEY,
        trace.run_id,
        report.snapshot.input_sha256,
        report.snapshot.recording_sha256,
        trace.scope.recording_id,
        report.snapshot.incident_id,
        "/demo/",
        "FrontStop",
        "_onset_ns",
        "2000000000",
        "1600000000",
        "2500000000",
        *(e.evidence_id for e in report.snapshot.evidence),
    ]:
        assert forbidden not in "".join(sent)
    assert KEY not in render_report(report) and "private-response" not in report.model_dump_json()
    assert Report.model_validate_json(report.model_dump_json()) == report
    schema = json.loads((ROOT / "contracts/v1/report.schema.json").read_text("utf8"))
    Draft202012Validator(schema).validate(report.model_dump(mode="json"))


def test_preview_is_offline_and_bound_to_destination_input_and_budget(capsys):
    factory = Mock(side_effect=AssertionError("must not read key or contact provider"))
    api = CloudGateway(PROFILES["deepseek"], factory)
    args = ["cloud", str(CASES / "stale.json"), "--provider", "deepseek", "--json"]
    assert execute(args, READER, cloud_factory=lambda _: api) == 0
    plan = json.loads(capsys.readouterr().out)
    schema = json.loads((ROOT / "contracts/v1/cloud-preview.schema.json").read_text("utf8"))
    Draft202012Validator(schema).validate(plan)
    snap = preflight(CASES / "stale.json", READER)
    token = plan["approval"]
    assert api.preview(snap, 200000).approval == token
    for name, snapshot, budget in (
        ("qwen", snap, 200000),
        ("deepseek", snap, 100000),
        ("deepseek", preflight(CASES / "uncertain.json", READER), 200000),
    ):
        with pytest.raises(InputError, match="Preview"):
            CloudGateway(PROFILES[name], factory).execute(snapshot, READER, budget, token)
    factory.assert_not_called()


def test_key_and_output_checked_before_dispatch(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    args = ["cloud", str(CASES / "stale.json"), "--provider", "deepseek", "--json"]
    assert execute(args, READER, cloud_factory=gateway) == 0
    approval = json.loads(capsys.readouterr().out)["approval"]
    args.extend(["--approve", approval])
    assert execute(args, READER, cloud_factory=gateway) == 2
    assert json.loads(capsys.readouterr().out)["code"] == "missing_key"
    output = tmp_path / "keep.html"
    output.write_text("keep")
    assert execute([*args, "-o", str(output)], READER, cloud_factory=gateway) == 2
    assert json.loads(capsys.readouterr().out)["code"] == "invalid_output"
    assert output.read_text() == "keep"


@pytest.mark.parametrize(
    "mode",
    [
        "parallel",
        "truncated",
        "extra",
        "wrong_tool",
        "duplicate",
        "bad_ref",
        "not_offered",
        "plain",
    ],
)
def test_invalid_response_cannot_dispatch(mode):
    data = envelope("inspect_recording")
    item = data["choices"][0]
    calls = item["message"]["tool_calls"]
    function = calls[0]["function"]
    if mode == "parallel":
        calls.append(calls[0])
    if mode == "truncated":
        item["finish_reason"] = "length"
    if mode == "extra":
        function["arguments"] = '{"choice":"inspect_recording","references":[],"path":"/tmp"}'
    if mode == "duplicate":
        function["arguments"] = '{"choice":"x","choice":"inspect_recording","references":[]}'
    if mode == "bad_ref":
        function["arguments"] = '{"choice":"inspect_recording","references":[1]}'
    if mode == "not_offered":
        function["arguments"] = '{"choice":"inspect_observation","references":[]}'
    if mode == "wrong_tool":
        function["name"] = "other"
    if mode == "plain":
        calls.clear()
    report = run(Mock(return_value=json.dumps(data).encode()))
    trace = report.investigation.trace
    assert trace.reason == "correction_limit" and not trace.receipts
    assert trace.metrics.usage.cost_microcny == 1520 and trace.metrics.rejected == 2
    assert (
        report.investigation.decision is None
        and report.rule_fallback.reason == "invalid_source_with_stale_scan"
    )


def test_refusal_is_terminal_without_retry_or_text_leak():
    data = envelope("inspect_recording")
    data["choices"][0]["message"]["refusal"] = "private refusal"
    report = run(Mock(return_value=json.dumps(data).encode()))
    assert report.runtime.outcome == "refused"
    assert len(report.runtime.steps) == 1 and report.runtime.steps[0].cost_microcny == 760
    assert not report.investigation.trace.receipts and report.investigation.decision is None
    assert "private refusal" not in report.model_dump_json()


def test_citation_correction():
    choices = [
        envelope(TOOLS[0]),
        envelope(TOOLS[1]),
        envelope("clock_alignment", [2]),
        envelope("clock_alignment", [1, 2]),
    ]
    transport = Mock(side_effect=[json.dumps(row).encode() for row in choices])
    result = run(transport, "uncertain")
    assert result.investigation.trace.metrics.rejected == 1
    assert result.investigation.trace.status == "completed"
    assert b"missing_citation" in transport.call_args.args[2]


def test_repeated_missing_citations_after_motion_cannot_publish():
    # Reproduce the NT-007 failure class. The real rejected payloads were not retained.
    responses = [envelope(tool) for tool in TOOLS[:3]]
    responses.extend([envelope("boundary_localized", [3]), envelope("review_conflict", [1, 3])])
    transport = Mock(side_effect=[json.dumps(item).encode() for item in responses])
    report = run(transport)
    trace = report.investigation.trace
    assert [(e.step, e.code) for e in trace.events if e.kind == "rejected"] == [
        (4, "missing_citation"),
        (5, "missing_citation"),
    ]
    assert trace.status == "failed" and trace.reason == "correction_limit"
    assert transport.call_count == trace.metrics.attempts == 5
    assert trace.metrics.executions == 3 and trace.metrics.usage_known
    assert trace.metrics.usage.cost_microcny == 5 * 760
    assert trace.accepted is report.investigation.decision is report.diagnosis is None
    assert report.rule_fallback.reason == "invalid_source_with_stale_scan"


@pytest.mark.parametrize(
    "status,reason",
    [
        (401, "provider_auth"),
        (402, "provider_quota"),
        (429, "provider_busy"),
        (503, "provider_unavailable"),
        (302, "provider_rejected"),
        (400, "provider_rejected"),
    ],
)
def test_http_failure_is_terminal_and_redacted(status, reason):
    with patch("nav2_triage.adapters.models.cloud.HTTPSConnection") as make:
        conn = make.return_value
        conn.getresponse.return_value.status = status
        report = run(post)
        assert make.call_count == 1 and make.call_args.args[0] == "api.deepseek.com"
        conn.close.assert_called_once()
        conn.getresponse.return_value.read.assert_not_called()
    assert report.investigation.trace.reason == reason
    assert not report.investigation.trace.metrics.usage_known
    assert report.rule_fallback and not report.diagnosis


def test_reservation_and_missing_usage():
    transport = Mock()
    assert run(transport, budget=1).investigation.trace.reason == "cost_limit"
    transport.assert_not_called()
    data = envelope("inspect_recording")
    del data["usage"]
    transport.return_value = json.dumps(data).encode()
    trace = run(transport).investigation.trace
    assert trace.reason == "usage_unknown" and not trace.metrics.usage_known and not trace.receipts
    assert transport.call_count == 1


@pytest.mark.parametrize(
    "payload", [b"{}", b"malformed", b"x" * (MAX_RESPONSE + 1), b'{"model":"a","model":"b"}']
)
def test_invalid_envelope(payload):
    trace = run(Mock(return_value=payload)).investigation.trace
    assert trace.reason == "provider_protocol" and not trace.metrics.usage_known


def test_foreign_model_not_trusted():
    transport = Mock(
        return_value=json.dumps(envelope("inspect_recording", model="other-model")).encode()
    )
    result = run(transport)
    assert result.investigation.trace.reason == "provider_protocol"
    assert transport.call_count == 1
    assert not result.investigation.trace.receipts


def test_successful_http_path_and_request_limits():
    with patch("nav2_triage.adapters.models.cloud.HTTPSConnection") as make:
        connection = make.return_value
        response = connection.getresponse.return_value
        response.status = 200
        response.read.return_value = b"ok"
        assert post(PROFILES["qwen"], KEY, b"{}", 1200) == b"ok"
        make.assert_called_once_with("dashscope.aliyuncs.com", timeout=1.2)
        args = connection.request.call_args.args
        assert args[:3] == ("POST", "/compatible-mode/v1/chat/completions", b"{}")
        assert args[3]["Authorization"] == "Bearer " + KEY
        response.read.assert_called_once_with(MAX_RESPONSE + 1)
        connection.close.assert_called_once()


def test_unknown_fact_is_denied_before_next_request(monkeypatch):
    from nav2_triage.application.tools import Checks
    from nav2_triage.harness.protocol import Fact, Result

    monkeypatch.setattr(
        Checks,
        "recording",
        lambda self: Result(
            status="ok", facts=(Fact(name="path", value="sensitive"),), evidence_ids=()
        ),
    )
    transport = Mock(return_value=json.dumps(envelope("inspect_recording")).encode())
    result = run(transport)
    assert result.investigation.trace.reason == "quote_unavailable"
    assert transport.call_count == 1
    assert b"sensitive" not in transport.call_args.args[2]


def test_failure_does_not_hide_prior_usage():
    result = run(
        Mock(
            side_effect=[
                json.dumps(envelope("inspect_recording")).encode(),
                ProviderFailure("provider_timeout"),
            ]
        )
    )
    trace = result.investigation.trace
    assert trace.metrics.usage.cost_microcny == 760 and not trace.metrics.usage_known
    raw = result.model_dump(mode="json")
    raw["cloud"]["disclosure"]["profile"]["provider"] = "qwen"
    with pytest.raises(ValidationError):
        Report.model_validate_json(json.dumps(raw))


def test_pair_retains_failed_run_and_excludes_rule_fallback(tmp_path, capsys):
    def completed(name):
        rows = [envelope(tool, model=PROFILES[name].model) for tool in TOOLS]
        rows.append(envelope("mechanism_supported", [1, 2, 3, 4, 5], PROFILES[name].model))
        return run(Mock(side_effect=[json.dumps(row).encode() for row in rows]), provider=name)

    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(completed("deepseek").model_dump_json(), encoding="utf-8")
    b.write_text(completed("qwen").model_dump_json(), encoding="utf-8")
    assert execute(["compare-cloud", str(a), str(b), "--json"], READER) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["same_decision"]
    schema = json.loads((ROOT / "contracts/v1/cloud-comparison.schema.json").read_text("utf8"))
    Draft202012Validator(schema).validate(data)
    b.write_text(
        run(Mock(side_effect=ProviderFailure("provider_busy")), provider="qwen").model_dump_json(),
        encoding="utf-8",
    )
    pair = compare(a, b)
    assert pair.same_decision is None and pair.runs[1].verdict is None
    assert not pair.runs[1].usage_known
    with pytest.raises(InputError, match="independent"):
        compare(a, a)
    b.write_text(
        run(
            Mock(side_effect=ProviderFailure("provider_busy")), "uncertain", "qwen"
        ).model_dump_json(),
        encoding="utf-8",
    )
    with pytest.raises(InputError, match="independent"):
        compare(a, b)

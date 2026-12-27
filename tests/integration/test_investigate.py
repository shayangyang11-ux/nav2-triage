"""End-to-end in-memory runs, including untrusted replies at the provider boundary."""

import json
import socket
from pathlib import Path
from threading import Event

import pytest

from nav2_triage.adapters.models.scripted import ScriptedModel, choose
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.diagnose import diagnose_incident
from nav2_triage.application.investigate import Investigator, Limits
from nav2_triage.application.preflight import locate
from nav2_triage.harness.protocol import NotSent, Reply, Usage

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
STALE = EXAMPLES / "incidents/stale.json"


class Probe(ScriptedModel):
    def __init__(self, rewrite=lambda c, a: a):
        self.rewrite = rewrite
        self.requests = []

    def respond(self, context, *, timeout_ms):
        self.requests.append(context)
        proposal = choose(context).model_dump(mode="json")
        mutated = self.rewrite(context, proposal)
        if isinstance(mutated, Reply):
            return mutated
        content = mutated if isinstance(mutated, str) else json.dumps(mutated)
        return Reply(
            content=content,
            usage=Usage(
                input_tokens=self.quote(context).input_tokens,
                output_tokens=len(content.encode()),
                cost_microusd=0,
            ),
        )


def investigate(model, path=STALE, **kwargs):
    return Investigator(McapReader(), model).investigate(path, **kwargs)


@pytest.mark.parametrize(
    ("case", "steps", "kind"),
    [
        ("incidents/stale", 6, "submit"),
        ("incidents/protection", 6, "submit"),
        ("incidents/uncertain", 3, "collect"),
        ("stop/manifest", 4, "collect"),
    ],
)
def test_adaptive_loop_and_receipt_pairing(case, steps, kind, monkeypatch):
    def reject_network(*args, **kwargs):
        pytest.fail("Network access in offline path")

    monkeypatch.setattr(socket.socket, "connect", reject_network)
    path = EXAMPLES / (case + ".json")
    model = Probe()
    result = investigate(model, path)
    trace = result.trace
    assert trace.status == "completed" and trace.accepted.kind == kind
    assert result.decision == diagnose_incident(path, McapReader()).decision
    assert len(model.requests) == trace.metrics.attempts == trace.metrics.steps == steps
    assert trace.metrics.executions == len(trace.receipts) == steps - 1
    assert trace.metrics.usage.cost_microusd == 0 and trace.metrics.usage_known
    assert [e.seq for e in trace.events] == list(range(1, len(trace.events) + 1))
    assert [e.kind for e in trace.events[-2:]] == ["validating", "completed"]
    assert [t.name for t in model.requests[0].tools] == ["inspect_recording"]
    for i, ctx in enumerate(model.requests):
        assert ctx.receipts == trace.receipts[:i]
        for item in ctx.receipts:
            assert item.call_id.startswith(trace.run_id + ":")
        raw = ctx.model_dump_json()
        assert all(
            secret not in raw
            for secret in (
                path.name,
                str(EXAMPLES),
                result.incident_id,
                "/demo/",
                "FrontStop",
                "synthetic-v1",
                "invalid source",
            )
        )
    for r in trace.receipts:
        assert [e.kind for e in trace.events if e.call_id == r.call_id] == ["intent", "receipt"]
    assert trace.metrics.usage.input_tokens == sum(
        len(c.model_dump_json().encode()) for c in model.requests
    )
    if kind == "submit":
        key = trace.receipts[-1].result.evidence_ids[0]
        found = locate(path, McapReader(), trace.run_id, key)
        assert found.role == "monitor" and found.input_sha256 == result.input_sha256
    else:
        assert "inspect_observation" not in {r.tool for r in trace.receipts}


@pytest.mark.parametrize(
    ("mutation", "reason"),
    [
        ("tool", "tool_denied"),
        ("skip", "tool_denied"),
        ("other", "scope_denied"),
        ("earlier", "scope_denied"),
        ("later", "scope_denied"),
    ],
)
def test_unauthorized_dispatch_is_never_attempted(mutation, reason):
    def edit(context, a):
        if mutation == "tool":
            a["tool"] = "execute_shell"
        elif mutation == "skip":
            a["tool"] = "inspect_navigation"
        elif mutation == "other":
            a["arguments"]["recording_id"] = "a" * 64
        elif mutation == "earlier":
            a["arguments"]["start_ns"] = "0"
        else:
            a["arguments"]["end_ns"] = "9999999999"
        return a

    result = investigate(Probe(edit))
    assert result.trace.reason == reason and result.trace.metrics.executions == 0
    assert not result.trace.receipts and result.decision is None
    assert not any(e.kind == "intent" for e in result.trace.events)


@pytest.mark.parametrize(
    "content",
    [
        '{"kind":"inspect",',
        "[]",
        '{"kind":"submit","kind":"inspect"}',
        '{"kind":"inspect","tool":"inspect_recording","arguments":{"path":"SECRET_LOCAL_PATH"}}',
        '[{"kind":"inspect"},{"kind":"submit"}]',
        "x" * 2000,
    ],
)
def test_invalid_actions_get_one_correction_and_never_leak(content):
    probe = Probe(lambda c, a: content)
    result = investigate(probe)
    assert probe.requests[1].feedback == "invalid_action"
    assert result.trace.reason == "correction_limit" and result.decision is None
    assert result.trace.metrics.rejected == 2 and not result.trace.receipts
    assert "SECRET_LOCAL_PATH" not in result.model_dump_json()


def test_truncated_valid_action_cannot_dispatch_until_complete():
    def edit(c, a):
        if c.step == 1:
            return Reply(
                content=json.dumps(a),
                complete=False,
                usage=Usage(input_tokens=1, output_tokens=1, cost_microusd=0),
            )
        return a

    result = investigate(Probe(edit))
    assert result.trace.status == "completed" and result.trace.metrics.rejected == 1
    assert result.trace.receipts[0].call_id.endswith(":2:0")


def test_identical_queries_reuse_once_then_stop():
    def repeat(c, a):
        return {
            "kind": "inspect",
            "tool": "inspect_recording",
            "arguments": c.scope.model_dump(mode="json"),
        }

    result = investigate(Probe(repeat), limits=Limits(tools=1))
    trace = result.trace
    assert trace.reason == "repeat_limit"
    assert trace.metrics.executions == 1 and trace.metrics.cache_hits == 1
    original, cached = trace.receipts
    assert cached.cached_from == original.call_id and cached.call_id != original.call_id
    assert original.query_sha256 == cached.query_sha256 and original.result == cached.result


@pytest.mark.parametrize(
    ("attack", "reason"),
    [
        ("missing", "missing_citation"),
        ("forged", "evidence_mismatch"),
        ("swapped", "evidence_mismatch"),
        ("foreign", "foreign_call"),
        ("claim", "unsupported_verdict"),
        ("duplicate", "duplicate_citation"),
        ("collect", "unsupported_collection"),
    ],
)
def test_publication_requires_exact_proof_and_domain_agreement(attack, reason):
    def edit(c, a):
        if a["kind"] == "inspect":
            return a
        refs = a["citations"]
        if attack == "missing":
            refs.pop()
        elif attack == "forged":
            refs[-1]["evidence_ids"][0] = "a" * 64
        elif attack == "swapped":
            x, y = refs[-1]["evidence_ids"], refs[-2]["evidence_ids"]
            x[0], y[0] = y[0], x[0]
        elif attack == "foreign":
            refs[0]["call_id"] = "c" * 32 + ":1:0"
        elif attack == "claim":
            a = {"kind": "submit", "verdict": "expected_stop", "citations": refs}
        elif attack == "duplicate":
            refs.append(refs[0])
        else:
            a = {"kind": "collect", "need": "clock_alignment", "citations": refs}
        return a

    result = investigate(Probe(edit))
    assert reason in [e.code for e in result.trace.events]
    assert result.trace.reason == "correction_limit"
    assert result.trace.accepted is result.decision is None
    assert len(result.trace.receipts) == 5


def test_cannot_skip_measurements_even_if_guess_is_right():
    result = investigate(
        Probe(lambda c, a: {"kind": "submit", "verdict": "mechanism_supported", "citations": []})
    )
    assert result.decision is None and result.trace.metrics.executions == 0
    assert "missing_preflight" in [e.code for e in result.trace.events]


def test_scope_and_references_are_fresh_for_every_run():
    before = investigate(ScriptedModel())
    after = investigate(ScriptedModel())
    assert before.trace.scope != after.trace.scope
    assert (
        before.trace.receipts[1].result.evidence_ids != after.trace.receipts[1].result.evidence_ids
    )
    assert before.trace.receipts[0].query_sha256 != after.trace.receipts[0].query_sha256


def test_permissions_narrow_during_model_turn():
    permitted = Event()
    permitted.set()

    def revoke(c, a):
        assert any(t.name == a["tool"] for t in c.tools)
        permitted.clear()
        return a

    result = investigate(Probe(revoke), allow=lambda name, scope: permitted.is_set())
    assert result.trace.reason == "tool_denied" and result.trace.metrics.executions == 0


def test_permission_expansion_does_not_change_frozen_snapshot():
    permitted = Event()

    def expand(c, a):
        assert not c.tools
        permitted.set()
        return a

    result = investigate(Probe(expand), allow=lambda name, scope: permitted.is_set())
    assert result.trace.reason == "tool_denied" and result.trace.metrics.executions == 0


def test_transient_retry_reuses_step_and_context():
    class Retry(Probe):
        def respond(self, context, *, timeout_ms):
            if not self.requests:
                self.requests.append(context)
                raise NotSent()
            return super().respond(context, timeout_ms=timeout_ms)

    probe = Retry()
    result = investigate(probe)
    assert probe.requests[0] == probe.requests[1]
    assert result.trace.status == "completed"
    assert result.trace.metrics.attempts == 7 and result.trace.metrics.steps == 6
    assert [e.attempt for e in result.trace.events if e.kind == "request" and e.step == 1] == [1, 2]


@pytest.mark.parametrize(
    ("limits", "reason", "executions"),
    [
        (Limits(steps=1), "step_limit", 1),
        (Limits(tools=0), "tool_limit", 0),
        (Limits(tools=3), "tool_limit", 3),
        (Limits(tokens=4096), "token_limit", 0),
        (Limits(context_bytes=32), "context_limit", 0),
        (Limits(tokens=5100), "token_limit", 1),
    ],
)
def test_budget_preserves_only_observed_facts(limits, reason, executions):
    result = investigate(ScriptedModel(), limits=limits)
    assert result.trace.reason == reason and result.trace.status == "failed"
    assert result.trace.metrics.executions == len(result.trace.receipts) == executions
    assert result.trace.accepted is result.decision is None

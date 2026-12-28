"""Domain-free runtime tests. No network, token provider or ROS packages required."""

from threading import Event

import pytest

from nav2_triage.harness.events import Journal, Limits
from nav2_triage.harness.ledger import ledger
from nav2_triage.harness.loop import CheckpointError, Run
from nav2_triage.harness.policy import Registry, Tool
from nav2_triage.harness.protocol import (
    Citation,
    Fact,
    Inspect,
    NotSent,
    Quote,
    Reply,
    Result,
    Scope,
    Submit,
    ToolSpec,
    Usage,
)

SCOPE = Scope(recording_id="1" * 64, start_ns="1", end_ns="10")
OK = Result(status="ok", facts=(Fact(name="ok", value="yes"),), evidence_ids=("2" * 64,))


class Stub:
    model_id = "test"
    accounting = "provider_tokens"

    def quote(self, context):
        return Quote(input_tokens=60, cost_microusd=0)

    def respond(self, context, *, timeout_ms):
        if not context.receipts:
            action = Inspect(kind="inspect", tool="read", arguments=context.scope)
        else:
            first = context.receipts[0]
            action = Submit(
                kind="submit",
                verdict="ok",
                citations=(
                    Citation(call_id=first.call_id, evidence_ids=first.result.evidence_ids),
                ),
            )
        return Reply(
            content=action.model_dump_json(),
            usage=Usage(input_tokens=50, output_tokens=40, cost_microusd=0),
        )


def runtime(
    model=None,
    handler=lambda scope: OK,
    spec=None,
    limits=None,
    allow=lambda name, scope: True,
    verify=lambda a, r: "approved",
    **kwargs,
):
    registry = Registry((Tool(spec or ToolSpec(name="read"), handler),))
    return Run(
        run_id="a" * 32,
        scope=SCOPE,
        registry=registry,
        model=model or Stub(),
        verify=verify,
        allow=allow,
        limits=limits or Limits(),
        **kwargs,
    )


def test_crash_during_metered_request_stops_without_reissuing_or_losing_charges():
    saved, calls = [], []

    class Interrupted(Stub):
        def respond(self, context, *, timeout_ms):
            calls.append("model")
            assert saved[-1].events[-1].kind == "request"
            assert not saved[-1].metrics.usage_known
            if context.receipts:
                raise SystemExit(91)
            return super().respond(context, timeout_ms=timeout_ms)

    def read(scope):
        calls.append("tool")
        return OK

    with pytest.raises(SystemExit):
        runtime(Interrupted(), read, persist=saved.append).run()
    assert [j.events[-1].kind for j in saved] == [
        "started",
        "request",
        "intent",
        "receipt",
        "request",
    ]
    pending = Journal.model_validate_json(saved[-1].model_dump_json())
    trace, decision = runtime(Interrupted(), read).run(pending)
    assert calls == ["model", "tool", "model"]
    assert trace.status == "failed" and trace.reason == "request_unsettled"
    assert decision is trace.accepted is None
    assert trace.receipts == saved[-2].receipts
    assert not trace.metrics.usage_known and trace.metrics.attempts == 2
    assert trace.metrics.executions == 1 and trace.metrics.usage.input_tokens == 50
    last = ledger(trace).steps[-1]
    assert last.cost_microcny is last.cost_microusd is None


def test_failed_request_checkpoint_blocks_dispatch():
    def persist(journal):
        if journal.events[-1].kind == "request":
            raise OSError("write failed")

    class Unreachable(Stub):
        def respond(self, context, *, timeout_ms):
            pytest.fail("request dispatched without durable intent")

    with pytest.raises(CheckpointError):
        runtime(Unreachable(), persist=persist).run()


def test_retry_intent_is_persisted_and_only_confirmed_not_sent_is_retryable():
    saved = []

    class Unsent(Stub):
        def respond(self, context, *, timeout_ms):
            raise NotSent()

    trace, _ = runtime(Unsent(), persist=saved.append).run()
    assert trace.reason == "transport_unavailable"
    assert [j.events[-1].attempt for j in saved] == [None, 1, 2]
    pending = saved[-1]
    assert runtime().run(pending)[0].reason == "request_unsettled"
    retry = pending.events[-2].model_copy(update={"code": "timeout"})
    forged = pending.model_copy(
        update={"events": (*pending.events[:-2], retry, pending.events[-1])}
    )
    with pytest.raises(ValueError, match="confirmed unsent"):
        runtime().run(forged)


def test_metered_resume_inherits_settlement_and_skips_committed_tool():
    saved = []
    runtime(persist=saved.append).run()
    checkpoint = next(j for j in saved if j.events[-1].kind == "receipt")
    with pytest.raises(ValueError, match="checkpoint writer"):
        runtime().run(checkpoint)
    trace, decision = runtime(
        handler=lambda scope: pytest.fail("replayed tool"), persist=saved.append
    ).run(checkpoint)
    assert decision == "approved" and trace.metrics.executions == 1
    assert trace.metrics.attempts == 2 and trace.metrics.usage.input_tokens == 100


@pytest.mark.parametrize(
    ("quoted", "reason"), [(49, "invalid settlement"), (60000, "remaining budget")]
)
def test_recovery_rechecks_individual_reservation_even_if_totals_match(quoted, reason):
    saved = []
    runtime(persist=saved.append).run()
    j = next(j for j in saved if j.events[-1].kind == "receipt")
    events = list(j.events)
    events[1] = events[1].model_copy(
        update={"reservation": Quote(input_tokens=quoted, cost_microusd=0)}
    )
    with pytest.raises(ValueError, match=reason):
        runtime(persist=saved.append).run(j.model_copy(update={"events": tuple(events)}))


def test_recovery_rejects_step_gap_and_duplicate_facts_in_latest_receipt():
    saved = []
    runtime(persist=saved.append).run()
    j = next(j for j in saved if j.events[-1].kind == "receipt")
    events = list(j.events)
    events[1] = events[1].model_copy(update={"step": 2})
    with pytest.raises(ValueError, match="Invalid investigation step"):
        j.model_copy(update={"events": tuple(events)}).validate_checkpoint()
    receipt = j.receipts[0].model_copy(
        update={"result": OK.model_copy(update={"facts": OK.facts * 2})}
    )
    with pytest.raises(ValueError, match="Invalid recorded tool output"):
        j.model_copy(update={"receipts": (receipt,)}).validate_checkpoint()


def test_cache_revocation_does_not_leave_a_phantom_dispatch(monkeypatch):
    revoked = Event()
    resolve = Registry.resolve
    resolved = []

    def revoke_after_lookup(*args):
        tool = resolve(*args)
        resolved.append(tool)
        if len(resolved) == 2:
            revoked.set()
        return tool

    class Repeat(Stub):
        def respond(self, context, *, timeout_ms):
            return super().respond(
                context.model_copy(update={"receipts": ()}), timeout_ms=timeout_ms
            )

    monkeypatch.setattr(Registry, "resolve", revoke_after_lookup)
    trace, decision = runtime(Repeat(), allow=lambda name, scope: not revoked.is_set()).run()
    assert trace.reason == "permission_revoked" and decision is None
    assert len(trace.receipts) == trace.metrics.executions == 1
    assert sum(e.kind == "intent" for e in trace.events) == 1


def test_run_is_single_use_and_state_isolated():
    run = runtime()
    trace, decision = run.run()
    assert trace.status == "completed" and decision == "approved"
    assert trace.events[1].offered == ("read",)
    with pytest.raises(RuntimeError, match="reused"):
        run.run()
    assert trace.metrics.usage.input_tokens == 100
    assert trace.metrics.usage.output_tokens == 80


def test_registry_fails_closed_on_duplicate_or_unresolved_dependency():
    tool = Tool(ToolSpec(name="read"), lambda s: OK)
    with pytest.raises(ValueError):
        Registry((tool, tool))
    with pytest.raises(ValueError):
        Registry((Tool(ToolSpec(name="write", requires=("missing",)), lambda s: OK),))


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("no_cost", "cost_limit"),
        ("quote_error", "quote_unavailable"),
        ("unknown", "usage_unknown"),
        ("excess_input", "reservation_exceeded"),
        ("excess_output", "reservation_exceeded"),
        ("excess_cost", "reservation_exceeded"),
        ("retry", "transport_unavailable"),
        ("secret", "model_error"),
    ],
)
def test_attempt_charge_and_error_classification(mode, expected):
    class Fault(Stub):
        def quote(self, context):
            if mode == "no_cost":
                return Quote(input_tokens=1, cost_microusd=1)
            if mode == "quote_error":
                raise RuntimeError("SECRET")
            return super().quote(context)

        def respond(self, context, *, timeout_ms):
            if mode == "secret":
                raise OSError("SECRET")
            if mode == "retry":
                raise NotSent()
            usage = Usage(
                input_tokens=61 if mode == "excess_input" else 60,
                output_tokens=4097 if mode == "excess_output" else 2,
                cost_microusd=1 if mode == "excess_cost" else 0,
            )
            return Reply(content="SECRET", usage=None if mode == "unknown" else usage)

    trace, approved = runtime(model=Fault()).run()
    assert approved is None and trace.reason == expected
    assert not trace.receipts and "SECRET" not in trace.model_dump_json()
    if mode in ("no_cost", "quote_error"):
        assert trace.metrics.attempts == 0
    if mode in ("unknown", "secret"):
        assert not trace.metrics.usage_known and trace.metrics.attempts == 1
    if mode == "retry":
        assert trace.metrics.attempts == 2 and trace.metrics.steps == 1


def test_cost_accumulates_across_attempts():
    class Metered(Stub):
        def quote(self, context):
            return Quote(input_tokens=60, cost_microusd=8)

        def respond(self, context, *, timeout_ms):
            response = super().respond(context, timeout_ms=timeout_ms)
            return response.model_copy(
                update={"usage": Usage(input_tokens=50, output_tokens=40, cost_microusd=6)}
            )

    trace, _ = runtime(model=Metered(), limits=Limits(cost_microusd=13)).run()
    assert trace.reason == "cost_limit" and trace.metrics.usage.cost_microusd == 6
    assert trace.metrics.attempts == trace.metrics.executions == 1


def test_timeout_discards_worker_completion_and_never_appends_late_receipt():
    release, finished = Event(), Event()

    def slow(scope):
        release.wait(2)
        finished.set()
        return OK

    run = runtime(handler=slow, spec=ToolSpec(name="read", timeout_ms=100))
    try:
        trace, decision = run.run()
        assert trace.reason == "tool_timeout" and decision is None
    finally:
        release.set()
    assert finished.wait(1)
    assert not trace.receipts and not run.receipts
    assert tuple(run.events) == trace.events and trace.events[-1].kind == "failed"


def test_response_after_wall_deadline_is_discarded():
    class Delayed(Stub):
        def respond(self, context, *, timeout_ms):
            nonlocal now
            now += 120_000_000_000
            return super().respond(context, timeout_ms=timeout_ms)

    now = 0
    trace, decision = runtime(model=Delayed(), clock=lambda: now).run()
    assert trace.reason == "wall_limit" and not trace.metrics.usage_known
    assert decision is None and not trace.receipts


def test_cancel_during_validation_prevents_publication():
    cancelled = Event()

    def verify(action, receipts):
        cancelled.set()
        return "late_decision"

    trace, decision = runtime(verify=verify, cancelled=cancelled.is_set).run()
    assert decision is None and trace.accepted is None and trace.status == "cancelled"
    assert len(trace.receipts) == 1


def test_cancel_before_model():
    trace, _ = runtime(cancelled=lambda: True).run()
    assert trace.status == "cancelled" and not trace.metrics.attempts


def test_revocation_during_execution_invalidates_result():
    revoked = Event()

    def revoke(scope):
        revoked.set()
        return OK

    trace, _ = runtime(handler=revoke, allow=lambda name, scope: not revoked.is_set()).run()
    assert trace.reason == "permission_revoked" and not trace.receipts


@pytest.mark.parametrize(
    ("case", "code"),
    [
        ("secret", "tool_error"),
        ("oversize", "tool_output_limit"),
        ("duplicate", "invalid_result"),
    ],
)
def test_tool_result_boundary(case, code):
    def tool(scope):
        if case == "secret":
            raise RuntimeError("SECRET")
        if case == "duplicate":
            return OK.model_copy(update={"facts": OK.facts * 2})
        return OK

    spec = ToolSpec(name="read", max_bytes=1 if case == "oversize" else 4096)
    trace, _ = runtime(handler=tool, spec=spec).run()
    assert trace.reason == code and not trace.receipts
    assert "SECRET" not in trace.model_dump_json()


def test_compaction_does_not_drop_required_receipts():
    trace, _ = runtime(limits=Limits(context_bytes=500)).run()
    assert trace.reason == "context_limit" and len(trace.receipts) == 1
    assert trace.metrics.attempts == 1

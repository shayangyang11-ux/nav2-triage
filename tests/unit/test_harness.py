"""Domain-free runtime tests. No network, token provider or ROS packages required."""

from threading import Event

import pytest

from nav2_triage.harness.events import Limits
from nav2_triage.harness.loop import Run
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

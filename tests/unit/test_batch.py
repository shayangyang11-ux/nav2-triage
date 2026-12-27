"""Atomic reservation, ordering, permission revocation and late-result isolation."""

from threading import Event
from time import perf_counter_ns

import pytest

from nav2_triage.harness.batch import run_batch
from nav2_triage.harness.budget import Budget
from nav2_triage.harness.events import Limits
from nav2_triage.harness.policy import Halt, Registry, Tool
from nav2_triage.harness.protocol import Result, Scope, ToolSpec

SCOPE = Scope(recording_id="1" * 64, start_ns="1", end_ns="5")
OK = Result(status="ok", facts=(), evidence_ids=())


def launch(first, second, budget, allow=lambda n, s: True, timeout=1500):
    registry = Registry(
        (
            Tool(ToolSpec(name="first", timeout_ms=timeout), first),
            Tool(ToolSpec(name="second", timeout_ms=timeout), second),
        )
    )
    return run_batch(registry, SCOPE, (), ("first", "second"), allow, budget, workers=2)


def budget(tools=2, cancelled=lambda: False):
    return Budget(Limits(tools=tools), perf_counter_ns, cancelled)


def test_all_or_none_before_dispatch():
    called = []

    def record(s):
        called.append(s)
        return OK

    for tools, denied in ((1, False), (2, True)):
        b = budget(tools)
        with pytest.raises(Halt) as exc:
            launch(record, record, b, lambda n, s, deny=denied: not deny or n == "first")
        assert exc.value.code == ("tool_denied" if denied else "tool_limit")
        assert not called and b.executions == 0


def test_inverted_completion_commits_in_requested_order():
    done = Event()
    b = budget()

    def first(_):
        assert b.executions == 2 and done.wait(1)
        return OK

    def second(_):
        assert b.executions == 2
        done.set()
        return OK

    assert [r.tool for r in launch(first, second, b)] == ["first", "second"]


@pytest.mark.parametrize(
    "reason", ["cancelled", "tool_timeout", "permission_revoked", "tool_error"]
)
def test_no_partial_results(reason):
    entered, release, finished, flag = Event(), Event(), Event(), Event()

    def slow(_):
        entered.set()
        release.wait(3)
        finished.set()
        return OK

    def control(_):
        assert entered.wait(1)
        if reason == "tool_error":
            raise RuntimeError("private")
        flag.set()
        if reason == "permission_revoked":
            release.set()
        return OK

    b = budget(cancelled=lambda: reason == "cancelled" and flag.is_set())
    try:
        with pytest.raises(Halt) as exc:
            launch(
                slow,
                control,
                b,
                lambda n, s: reason != "permission_revoked" or not flag.is_set(),
                150 if reason == "tool_timeout" else 1500,
            )
        assert exc.value.code == reason and b.executions == 2
    finally:
        release.set()
    assert finished.wait(1)

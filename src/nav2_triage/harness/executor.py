"""Supervise trusted, side-effect-free callbacks. Only the caller can commit a result."""

from collections.abc import Callable
from concurrent.futures import Future
from threading import Thread
from time import perf_counter_ns

from nav2_triage.harness.budget import Budget
from nav2_triage.harness.policy import Halt
from nav2_triage.harness.protocol import Result, ToolSpec


def supervise[T](work: Callable[[], T], budget: Budget, timeout_ms: int, code: str) -> T:
    """A late worker can only resolve its private future, never the run journal."""
    limit = min(timeout_ms, budget.remaining())
    deadline = perf_counter_ns() + limit * 1_000_000
    started = budget.elapsed()
    future: Future[T] = Future()

    def worker() -> None:
        try:
            budget.remaining()
            if perf_counter_ns() >= deadline:
                raise Halt(code + "_timeout")
            future.set_result(work())
        except BaseException as exc:
            future.set_exception(exc)

    Thread(target=worker, name="triage-" + code, daemon=True).start()
    while True:
        budget.remaining()
        left = (deadline - perf_counter_ns()) / 1_000_000_000
        if left <= 0 or budget.elapsed() - started >= limit:
            raise Halt(code + "_timeout")
        if future.done():
            return future.result()
        # Poll cancellation independently of an unresponsive callback.
        try:
            future.exception(timeout=min(0.02, left))
        except TimeoutError:
            continue


def validate_result(result: Result, spec: ToolSpec) -> Result:
    checked = Result.model_validate(result, strict=True)
    if len(checked.model_dump_json().encode()) > spec.max_bytes:
        raise Halt("tool_output_limit")
    if len({f.name for f in checked.facts}) != len(checked.facts) or len(
        set(checked.evidence_ids)
    ) != len(checked.evidence_ids):
        raise Halt("invalid_result")
    return checked

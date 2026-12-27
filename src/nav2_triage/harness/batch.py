"""Read-only checks on one authorized prefix. No worker receives the journal or a commit hook."""

from concurrent.futures import FIRST_COMPLETED, Future, wait
from dataclasses import dataclass
from threading import BoundedSemaphore, Event, Thread
from time import perf_counter_ns

from nav2_triage.harness.budget import Budget
from nav2_triage.harness.executor import validate_result
from nav2_triage.harness.policy import Authorize, Halt, Registry, Tool
from nav2_triage.harness.protocol import Inspect, Receipt, Result, Scope

# A timed-out callback retains its slot until it exits. Never spawn unbounded replacements.
_SLOTS = BoundedSemaphore(4)


@dataclass(frozen=True, slots=True)
class Measurement:
    tool: str
    result: Result
    duration_us: int


def _dispatch(
    group: tuple[Tool, ...], scope: Scope, allow: Authorize, budget: Budget
) -> tuple[Measurement, ...]:
    closed = Event()
    futures: list[Future[Measurement]] = []
    limit = min(budget.remaining(), *(t.spec.timeout_ms for t in group))
    deadline = perf_counter_ns() + limit * 1_000_000
    started = budget.elapsed()

    def check() -> None:
        budget.remaining()
        if closed.is_set() or perf_counter_ns() >= deadline or budget.elapsed() - started >= limit:
            raise Halt("tool_timeout")

    def invoke(tool: Tool, future: Future[Measurement]) -> None:
        try:
            check()
            if not allow(tool.spec.name, scope):
                raise Halt("permission_revoked")
            check()
            start = perf_counter_ns()
            value = tool.handler(scope)
            elapsed = (perf_counter_ns() - start) // 1000
            result = validate_result(value, tool.spec)
            check()
            future.set_result(Measurement(tool.spec.name, result, elapsed))
        except BaseException as exc:
            future.set_exception(exc)
        finally:
            _SLOTS.release()

    held = 0
    try:
        for _ in group:
            if not _SLOTS.acquire(blocking=False):
                raise Halt("worker_busy")
            held += 1
        for tool in group:
            f: Future[Measurement] = Future()
            futures.append(f)
            Thread(target=invoke, args=(tool, f), daemon=True, name="triage-audit").start()
            held -= 1
        pending = set(futures)
        while pending:
            check()
            done, pending = wait(
                pending,
                timeout=min(0.01, max(0, (deadline - perf_counter_ns()) / 1e9)),
                return_when=FIRST_COMPLETED,
            )
            for f in done:
                f.result()
        check()
        return tuple(f.result() for f in futures)
    except Halt:
        raise
    except Exception as exc:
        raise Halt("tool_error") from exc
    finally:
        closed.set()
        for _ in range(held):
            _SLOTS.release()


def run_batch(
    registry: Registry,
    scope: Scope,
    prior: tuple[Receipt, ...],
    names: tuple[str, ...],
    allow: Authorize,
    budget: Budget,
    *,
    workers: int = 1,
) -> tuple[Measurement, ...]:
    """Caller supplies an independent cohort. Charge every branch, return all or none."""
    if workers not in (1, 2) or not 1 <= len(names) <= 2 or len(set(names)) != len(names):
        raise Halt("invalid_batch")
    done = {r.tool for r in prior}
    if done.intersection(names):
        raise Halt("repeat_limit")
    offered = registry.available(scope, prior, allow)
    tools = tuple(
        registry.resolve(Inspect(kind="inspect", tool=n, arguments=scope), scope, offered, allow)
        for n in names
    )

    def recheck() -> None:
        budget.remaining()
        if any(not allow(n, scope) for n in (*done, *names)):
            raise Halt("permission_revoked")

    recheck()
    budget.tool(len(tools))
    results: list[Measurement] = []
    for i in range(0, len(tools), workers):
        recheck()
        results.extend(_dispatch(tools[i : i + workers], scope, allow, budget))
    recheck()
    return tuple(results)

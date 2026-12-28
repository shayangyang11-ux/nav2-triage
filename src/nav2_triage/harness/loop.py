"""Single-writer serial investigation loop. Construct a fresh Run for each input."""

from collections.abc import Callable
from functools import partial
from threading import Lock
from time import perf_counter_ns
from typing import Literal, TypedDict

from nav2_triage.harness.budget import Budget
from nav2_triage.harness.context import build_context, fingerprint
from nav2_triage.harness.events import Event, Journal, Limits, Metrics, Trace, check_citations
from nav2_triage.harness.executor import supervise, validate_result
from nav2_triage.harness.policy import Authorize, Halt, Registry, decode, query_key
from nav2_triage.harness.protocol import (
    CacheScope,
    Cancelled,
    Clock,
    Context,
    Final,
    Inspect,
    Model,
    NotSent,
    Planner,
    ProviderFailure,
    Quote,
    Receipt,
    Rejection,
    Reply,
    Scope,
    ToolSpec,
    Verifier,
)


class _Stamp(TypedDict):
    seq: int
    step: int
    elapsed_ms: int


class CheckpointError(Exception):
    """Persistence failed. Never replace the previous durable state with a failed run."""


class Run[T]:
    def __init__(
        self,
        *,
        run_id: str,
        scope: Scope,
        registry: Registry,
        model: Model,
        verify: Verifier[T],
        allow: Authorize,
        limits: Limits,
        clock: Clock = perf_counter_ns,
        cancelled: Cancelled = lambda: False,
        persist: Callable[[Journal], None] | None = None,
        planner: Planner | None = None,
        cache_scope: CacheScope | None = None,
    ) -> None:
        self._started = Lock()
        self.persist = persist
        self.planner = planner
        self.cache_scope = cache_scope
        self.run_id = run_id
        self.scope = scope
        self.registry = registry
        self.model = model
        self.verify = verify
        self.allow = allow
        self.budget = Budget(limits, clock, cancelled)
        self.events: list[Event] = []
        self.receipts: list[Receipt] = []
        self.cache: dict[str, Receipt] = {}
        self.reused: set[str] = set()
        self.step = self.rejected = 0
        self.feedback: str | None = None

    def _record(self, event: Event) -> None:
        self.events.append(event)

    def _checkpoint(self) -> None:
        if self.persist is not None:
            try:
                self.persist(self._journal())
            except Exception as exc:
                raise CheckpointError from exc

    def _stamp(self) -> _Stamp:
        return {"seq": len(self.events) + 1, "step": self.step, "elapsed_ms": self.budget.elapsed()}

    def _check_grants(self) -> None:
        self.budget.remaining()
        if any(not self.allow(r.tool, self.scope) for r in self.receipts):
            raise Halt("permission_revoked")

    def _ask(self, context: Context) -> Reply:
        for attempt in (1, 2):
            self._check_grants()
            try:
                quote = Quote.model_validate(
                    supervise(
                        partial(self.model.quote, context),
                        self.budget,
                        self.budget.limits.model_ms,
                        "quote",
                    )
                )
            except Halt:
                raise
            except Exception as exc:
                raise Halt("quote_unavailable") from exc
            self._check_grants()
            self.budget.reserve(quote)
            self._record(
                Event(
                    **self._stamp(),
                    kind="request",
                    attempt=attempt,
                    offered=tuple(s.name for s in context.tools),
                    reservation=quote,
                    context_sha256=fingerprint(context),
                    guidance=context.guidance,
                )
            )
            # A crash during a billable request leaves an explicit uncertain outcome.
            # Only a confirmed NotSent in this live process permits another attempt.
            if self.persist is not None and self.model.accounting == "provider_tokens":
                self._checkpoint()
                self._check_grants()
            timeout = min(self.budget.limits.model_ms, self.budget.remaining())
            started_us = self.budget.elapsed_us()
            try:
                reply = supervise(
                    partial(self.model.respond, context, timeout_ms=timeout),
                    self.budget,
                    timeout,
                    "model",
                )
                reply = Reply.model_validate(reply)
            except NotSent as exc:
                if attempt == 2:
                    raise Halt("transport_unavailable") from exc
                elapsed_us = self.budget.elapsed_us() - started_us
                self._record(
                    Event(
                        **self._stamp(),
                        kind="retry",
                        attempt=attempt,
                        code="not_sent",
                        duration_us=elapsed_us,
                    )
                )
                continue
            except ProviderFailure as exc:
                self.budget.known = False
                raise Halt(exc.code) from None
            except (Halt, KeyboardInterrupt):
                self.budget.known = False
                raise
            except Exception as exc:
                self.budget.known = False
                raise Halt("model_error") from exc
            elapsed_us = self.budget.elapsed_us() - started_us
            self._record(
                Event(
                    **self._stamp(),
                    kind="response",
                    duration_us=elapsed_us,
                    attempt=attempt,
                    usage=reply.usage,
                    returned_model=reply.returned_model,
                )
            )
            if reply.refused and reply.usage is None:
                self.budget.known = False
                raise Halt("model_refusal")
            self.budget.settle(quote, reply.usage)
            if reply.refused:
                raise Halt("model_refusal")
            return reply
        raise AssertionError("unreachable")

    def _execute(
        self, action: Inspect, offered: tuple[ToolSpec, ...], *, retry: bool = False
    ) -> None:
        self._check_grants()
        tool = self.registry.resolve(action, self.scope, offered, self.allow)
        key = query_key(action, tool.spec, self.cache_scope)
        call_id = f"{self.run_id}:{self.step}:0"
        if key in self.reused:
            raise Halt("repeat_limit")
        cached = self.cache.get(key)
        if retry and (cached or self.events[-1].query_sha256 != key):
            raise Halt("invalid_pending_call")
        if cached is None:
            self.budget.tool()
        intent = Event(
            **self._stamp(),
            kind="redispatch" if retry else "intent",
            tool=action.tool,
            call_id=call_id,
            query_sha256=key,
        )
        if cached is None:
            self._record(intent)
            self._checkpoint()
            self._check_grants()
        started_us = self.budget.elapsed_us()
        if cached is None:

            def invoke():
                if not self.allow(action.tool, self.scope):
                    raise Halt("permission_revoked")
                return tool.handler(action.arguments)

            try:
                result = supervise(invoke, self.budget, tool.spec.timeout_ms, "tool")
                result = validate_result(result, tool.spec)
            except Halt:
                raise
            except Exception as exc:
                raise Halt("tool_error") from exc
        else:
            result = cached.result
        self._check_grants()
        if not self.allow(action.tool, self.scope):
            raise Halt("permission_revoked")
        duration_us = self.budget.elapsed_us() - started_us
        receipt = Receipt(
            call_id=call_id,
            tool=action.tool,
            query_sha256=key,
            result=result,
            elapsed_ms=duration_us // 1000,
            cached_from=cached.call_id if cached else None,
        )
        if cached is None:
            self.cache[key] = receipt
        else:
            # A cache read never dispatches. Publish its intent and hit together,
            # even when permission was revoked between lookup and commit.
            self._record(intent)
            self.reused.add(key)
        self.receipts.append(receipt)
        self._record(
            Event(
                **self._stamp(),
                kind="cache_hit" if cached else "receipt",
                duration_us=duration_us,
                tool=action.tool,
                call_id=call_id,
                query_sha256=key,
                code=result.status,
            )
        )
        self._checkpoint()

    def _reject(self, reason: str) -> None:
        self.rejected += 1
        self._record(Event(**self._stamp(), kind="rejected", code=reason))
        if self.rejected > 1:
            raise Halt("correction_limit")
        self.feedback = reason
        self._checkpoint()

    def _investigate(self) -> tuple[Final, T]:
        if self.events[-1].kind == "request":
            raise Halt("request_unsettled")
        if self.events[-1].kind in ("intent", "redispatch"):
            pending = self.events[-1]
            offered = self.registry.available(self.scope, tuple(self.receipts), self.allow)
            self._execute(
                Inspect(kind="inspect", tool=pending.tool or "", arguments=self.scope),
                offered,
                retry=True,
            )
        for step in range(self.step + 1, self.budget.limits.steps + 1):
            self._check_grants()
            self.step = step
            prior = tuple(self.receipts)
            offered = self.registry.available(self.scope, prior, self.allow)
            guidance = (
                self.planner(
                    offered,
                    prior,
                    self.budget.limits.tools - self.budget.executions,
                    self.budget.limits.steps - step + 1,
                )
                if self.planner
                else None
            )
            context = build_context(
                step, self.scope, offered, prior, self.feedback, self.budget.limits, guidance
            )
            reply = self._ask(context)
            self._check_grants()
            self.feedback = None
            try:
                if not reply.complete:
                    raise ValueError("Incomplete response")
                action = decode(reply.content)
            except (ValueError, RecursionError):
                self._reject("invalid_action")
                continue
            if isinstance(action, Inspect):
                self._execute(action, context.tools)
                continue
            self._record(Event(**self._stamp(), kind="validating", code=action.kind))
            failure = check_citations(action, prior)
            if failure is not None:
                self._reject(failure)
                continue
            decision = supervise(
                partial(self.verify, action, prior), self.budget, 5000, "validation"
            )
            self._check_grants()
            if isinstance(decision, Rejection):
                self._reject(decision.code)
                continue
            return action, decision
        raise Halt("step_limit")

    def _restore(self, checkpoint: Journal) -> None:
        if (
            checkpoint.run_id != self.run_id
            or checkpoint.scope != self.scope
            or checkpoint.cache_scope != self.cache_scope
            or checkpoint.tools != self.registry.specs
            or checkpoint.limits != self.budget.limits
            or checkpoint.model_id != self.model.model_id
            or checkpoint.accounting != self.model.accounting
        ):
            raise ValueError("Run context changed")
        checkpoint.validate_checkpoint()
        last = checkpoint.events[-1]
        if (
            checkpoint.accounting == "provider_tokens"
            and last.kind != "request"
            and self.persist is None
        ):
            raise ValueError("Resuming a metered run requires a checkpoint writer")
        self.events.extend(checkpoint.events)
        self.receipts.extend(checkpoint.receipts)
        self.cache = {r.query_sha256: r for r in self.receipts if not r.cached_from}
        self.reused = {r.query_sha256 for r in self.receipts if r.cached_from}
        self.feedback = last.code if last.kind == "rejected" else None
        metrics = checkpoint.metrics
        self.step, self.rejected = metrics.steps, metrics.rejected
        self.budget.prior_ms = metrics.elapsed_ms
        self.budget.usage = metrics.usage
        self.budget.known = metrics.usage_known
        self.budget.attempts = metrics.attempts
        self.budget.executions = metrics.executions

    def run(self, checkpoint: Journal | None = None) -> tuple[Trace, T | None]:
        if not self._started.acquire(blocking=False):
            raise RuntimeError("A run cannot be resumed or reused")
        if checkpoint is None:
            self._record(Event(**self._stamp(), kind="started"))
            self._checkpoint()
        else:
            self._restore(checkpoint)
        accepted: Final | None = None
        verified: T | None = None
        status: Literal["completed", "failed", "cancelled"]
        try:
            proposal, decision = self._investigate()
            self._check_grants()
            accepted = proposal
            verified = decision
            status, reason = "completed", proposal.kind
        except CheckpointError:
            raise
        except Halt as exc:
            status = "cancelled" if exc.code == "cancelled" else "failed"
            reason = exc.code
        except KeyboardInterrupt:
            status, reason = "cancelled", "cancelled"
        except Exception:
            status, reason = "failed", "internal_error"
        if status != "completed":
            accepted, verified = None, None
        self._record(Event(**self._stamp(), kind=status, code=reason))
        trace = Trace(
            **self._journal().model_dump(), status=status, reason=reason, accepted=accepted
        )
        return trace, verified

    def _journal(self) -> Journal:
        metrics = Metrics(
            steps=self.step,
            attempts=self.budget.attempts,
            executions=self.budget.executions,
            cache_hits=len(self.reused),
            rejected=self.rejected,
            elapsed_ms=self.budget.elapsed(),
            usage=self.budget.usage,
            usage_known=self.budget.known and self.events[-1].kind != "request",
        )
        return Journal(
            cache_scope=self.cache_scope,
            run_id=self.run_id,
            model_id=self.model.model_id,
            accounting=self.model.accounting,
            scope=self.scope,
            tools=self.registry.specs,
            limits=self.budget.limits,
            metrics=metrics,
            events=tuple(self.events),
            receipts=tuple(self.receipts),
        )

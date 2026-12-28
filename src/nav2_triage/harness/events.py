"""Per-run, single-writer event log. No prompt, provider reply or exception body is logged."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from nav2_triage.harness.budget import Limits as Limits
from nav2_triage.harness.context import build_context, fingerprint
from nav2_triage.harness.executor import validate_result
from nav2_triage.harness.policy import Halt, query_key
from nav2_triage.harness.protocol import (
    CacheScope,
    Count,
    Final,
    Inspect,
    Name,
    Receipt,
    Scope,
    ToolSpec,
    Usage,
    Wire,
)
from nav2_triage.harness.transitions import Event as Event
from nav2_triage.harness.transitions import validate_flow


class Metrics(Wire):
    steps: Count
    attempts: Count
    executions: Count
    cache_hits: Count
    rejected: Count
    elapsed_ms: Count
    usage: Usage
    usage_known: bool


def check_citations(action: Final, receipts: tuple[Receipt, ...]) -> str | None:
    """Account for original results, including negative checks, exactly once."""
    expected = {r.call_id: r.result.evidence_ids for r in receipts if not r.cached_from}
    provided = {c.call_id: c.evidence_ids for c in action.citations}
    if len(provided) != len(action.citations):
        return "duplicate_citation"
    if provided.keys() - expected.keys():
        return "foreign_call"
    if expected.keys() - provided.keys():
        return "missing_citation"
    if any(provided[k] != ids for k, ids in expected.items()):
        return "evidence_mismatch"
    return None


class Journal(Wire):
    cache_scope: CacheScope | None = Field(default=None, exclude_if=lambda v: v is None)
    version: Literal["1"] = "1"
    run_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    model_id: Name
    accounting: Literal["offline_bytes", "provider_tokens"]
    scope: Scope
    tools: tuple[ToolSpec, ...]
    limits: Limits
    metrics: Metrics
    events: tuple[Event, ...]
    receipts: tuple[Receipt, ...]

    def validate_checkpoint(self) -> None:
        """Only settled boundaries and a pending provider intent can be restored."""
        if not self.events:
            raise ValueError("Missing checkpoint events")
        last = self.events[-1]
        if last.kind == "request" and self.accounting == "provider_tokens":
            if self.metrics.usage_known:
                raise ValueError("Pending request cannot have known usage")
        elif last.kind not in (
            "started",
            "intent",
            "redispatch",
            "receipt",
            "cache_hit",
            "rejected",
        ):
            raise ValueError("Not a checkpoint boundary")
        elif not self.metrics.usage_known:
            raise ValueError("Checkpoint has unsettled usage")
        self.cancelled()

    def cancelled(self) -> "Trace":
        end = Event(
            seq=len(self.events) + 1,
            step=self.metrics.steps,
            elapsed_ms=self.metrics.elapsed_ms,
            kind="cancelled",
            code="cancelled",
        )
        return Trace(
            **self.model_dump(exclude={"events"}),
            events=(*self.events, end),
            status="cancelled",
            reason="cancelled",
            accepted=None,
        )


class Trace(Journal):
    status: Literal["completed", "failed", "cancelled"]
    reason: Name
    accepted: Final | None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if not self.events or self.events[0].kind != "started":
            raise ValueError("Trace must begin with started")
        end = self.events[-1]
        if (
            end.kind != self.status
            or end.code != self.reason
            or any(e.kind in ("completed", "failed", "cancelled") for e in self.events[:-1])
        ):
            raise ValueError("Invalid terminal transition")
        if (self.status == "completed") != (self.accepted is not None):
            raise ValueError("Only completed runs may publish")
        if self.accepted and (
            self.reason != self.accepted.kind
            or self.events[-2].code not in (None, self.accepted.kind)
            or self.events[-2].kind != "validating"
            or check_citations(self.accepted, self.receipts)
        ):
            raise ValueError("Unverified action or citation")
        if any(e.seq != i for i, e in enumerate(self.events, 1)):
            raise ValueError("Event sequence gap")
        if any(
            e.returned_model is not None
            and (e.kind != "response" or self.accounting != "provider_tokens")
            for e in self.events
        ):
            raise ValueError("Unexpected provider model")
        charges = validate_flow(self.events, self.limits)
        if any(e.usage is not None and e.kind != "response" for e in self.events):
            raise ValueError("Usage outside a response")
        if self.metrics.usage_known and not charges.known:
            raise ValueError("Missing response usage")
        if self.metrics.usage != charges.usage:
            raise ValueError("Charge mismatch")
        if self.status == "completed" and (
            not self.metrics.usage_known
            or self.metrics.executions + self.metrics.cache_hits
            != len(self.receipts) + sum(e.kind == "redispatch" for e in self.events)
            or self.metrics.usage.input_tokens + self.metrics.usage.output_tokens
            > self.limits.tokens
            or self.metrics.usage.cost_microusd > self.limits.cost_microusd
            or self.metrics.usage.cost_microcny > self.limits.cost_microcny
        ):
            raise ValueError("Incomplete or out-of-budget run")
        if (
            self.metrics.steps != end.step
            or self.metrics.elapsed_ms < end.elapsed_ms
            or self.metrics.steps > self.limits.steps
            or (
                self.metrics.executions > self.limits.tools
                or self.metrics.attempts != charges.attempts
                or self.metrics.cache_hits != sum(e.kind == "cache_hit" for e in self.events)
                or self.metrics.rejected != sum(e.kind == "rejected" for e in self.events)
                or self.metrics.executions
                != sum(e.kind in ("intent", "redispatch") for e in self.events)
                - self.metrics.cache_hits
            )
        ):
            raise ValueError("Metrics conflict with run log or limits")
        self._check_calls()
        return self

    def _check_calls(self) -> None:
        specs = {t.name: t for t in self.tools}
        offers: dict[int, tuple[str, ...]] = {}
        pending: dict[str, Event] = {}
        committed: dict[str, Receipt] = {}
        originals: set[str] = set()
        reused: set[str] = set()
        feedback = None
        attempt: Event | None = None
        previous = self.events[0]
        spent = 0
        for event in self.events:
            if event.duration_us is not None and (
                event.kind not in ("receipt", "cache_hit", "response", "retry")
                or event.duration_us > event.elapsed_ms * 1000 + 999
            ):
                raise ValueError("Invalid callback duration")
            if event.kind in ("receipt", "redispatch"):
                spent += 1
            if event.guidance and (
                event.kind != "request"
                or event.guidance.tools_left != self.limits.tools - spent
                or event.guidance.steps_left != self.limits.steps - event.step + 1
            ):
                raise ValueError("Unexpected guidance or budget")
            if event.step < previous.step or event.elapsed_ms < previous.elapsed_ms:
                raise ValueError("Non-monotonic journal")
            if event.kind == "rejected":
                feedback = event.code
            if event.kind == "request":
                names = event.offered or ()
                done = {r.tool for r in committed.values()}
                if (
                    event.offered is None
                    or len(names) != len(set(names))
                    or not set(names) <= specs.keys()
                    or any(not set(specs[name].requires) <= done for name in names)
                ):
                    raise ValueError("Invalid tool snapshot or reservation")
                if event.attempt != (2 if previous.kind == "retry" else 1) or attempt is not None:
                    raise ValueError("Invalid attempt sequence")
                if (
                    event.attempt == 2
                    and event.context_sha256 != self.events[event.seq - 3].context_sha256
                ):
                    raise ValueError("Retry changed the model context")
                try:
                    ctx = build_context(
                        event.step,
                        self.scope,
                        tuple(specs[n] for n in names),
                        tuple(committed.values()),
                        feedback,
                        self.limits,
                        event.guidance,
                    )
                except Halt as exc:
                    raise ValueError("Invalid context size") from exc
                if fingerprint(ctx) != event.context_sha256:
                    raise ValueError("Model context mismatch")
                offers[event.step] = names
                attempt = event
            if event.kind in ("response", "retry"):
                if attempt is None or (event.step, event.attempt) != (
                    attempt.step,
                    attempt.attempt,
                ):
                    raise ValueError("Unpaired attempt")
                if event.kind == "response":
                    feedback = None
                attempt = None
            previous = event
            if event.kind not in ("intent", "redispatch", "receipt", "cache_hit"):
                continue
            key = f"{self.run_id}:{event.step}:0"
            if (
                event.call_id != key
                or event.tool not in specs
                or event.tool not in offers.get(event.step, ())
                or key in committed
            ):
                raise ValueError("Unexpected tool or call ID")
            if event.kind == "intent":
                request = Inspect(kind="inspect", tool=event.tool, arguments=self.scope)
                if query_key(request, specs[event.tool], self.cache_scope) != event.query_sha256:
                    raise ValueError("Invalid pending query key")
                if event.query_sha256 in reused or (
                    event.query_sha256 in originals and self.events[event.seq].kind != "cache_hit"
                ):
                    raise ValueError("Repeated dispatch of an already committed query")
                if key in pending:
                    raise ValueError("Duplicate intent")
                pending[key] = event
                continue
            if event.kind == "redispatch":
                original = pending.get(key)
                if (
                    not original
                    or original.tool != event.tool
                    or original.query_sha256 != event.query_sha256
                ):
                    raise ValueError("Redispatch without matching intent")
                continue
            intent = pending.pop(key, None)
            if not intent or len(committed) >= len(self.receipts):
                raise ValueError("Unpaired tool result")
            r = self.receipts[len(committed)]
            action = Inspect(kind="inspect", tool=r.tool, arguments=self.scope)
            if (
                r.call_id != key
                or r.tool != intent.tool
                or r.tool != event.tool
                or event.code != r.result.status
                or intent.query_sha256 != r.query_sha256
                or event.query_sha256 != r.query_sha256
                or query_key(action, specs[r.tool], self.cache_scope) != r.query_sha256
            ):
                raise ValueError("Mismatched receipt")
            if (event.kind == "cache_hit") != (r.cached_from is not None):
                raise ValueError("Cache source missing or unexpected")
            if event.duration_us is not None and event.duration_us // 1000 != r.elapsed_ms:
                raise ValueError("Receipt duration mismatch")
            try:
                validate_result(r.result, specs[r.tool])
            except Halt as exc:
                raise ValueError("Invalid recorded tool output") from exc
            if r.cached_from:
                source = committed.get(r.cached_from)
                if (
                    not source
                    or source.cached_from
                    or source.query_sha256 != r.query_sha256
                    or source.result != r.result
                ):
                    raise ValueError("Invalid cache source")
                reused.add(r.query_sha256)
            else:
                originals.add(r.query_sha256)
            committed[key] = r
        if len(committed) != len(self.receipts) or (
            (pending or attempt) and self.status == "completed"
        ):
            raise ValueError("Unpaired calls")

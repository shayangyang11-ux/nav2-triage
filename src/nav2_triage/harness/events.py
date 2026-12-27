"""Per-run, single-writer event log. No prompt, provider reply or exception body is logged."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from nav2_triage.harness.context import build_context, fingerprint
from nav2_triage.harness.policy import Halt, query_key
from nav2_triage.harness.protocol import (
    CacheScope,
    CallId,
    Count,
    Digest,
    Final,
    Guidance,
    Inspect,
    Name,
    Quote,
    Receipt,
    Scope,
    ToolSpec,
    Usage,
    Wire,
)


class Limits(Wire):
    steps: int = Field(default=8, ge=1, le=8)
    tools: int = Field(default=6, ge=0, le=6)
    wall_ms: int = Field(default=120000, ge=1, le=120000)
    model_ms: int = Field(default=30000, ge=1, le=30000)
    tokens: int = Field(default=60000, ge=1, le=60000)
    output_tokens: int = Field(default=4096, ge=1, le=4096)
    context_bytes: int = Field(default=16384, ge=1, le=16384)
    cost_microusd: int = Field(default=0, ge=0)
    cost_microcny: Count = Field(default=0, exclude_if=lambda v: v == 0)


class Event(Wire):
    duration_us: Count | None = Field(default=None, exclude_if=lambda v: v is None)
    schema_version: Literal["1"] = "1"
    seq: int
    step: Count
    elapsed_ms: Count
    kind: Literal[
        "started",
        "request",
        "response",
        "retry",
        "rejected",
        "intent",
        "redispatch",
        "receipt",
        "cache_hit",
        "validating",
        "completed",
        "failed",
        "cancelled",
    ]
    attempt: int | None = None
    offered: tuple[Name, ...] | None = None
    context_sha256: Digest | None = None
    guidance: Guidance | None = Field(default=None, exclude_if=lambda v: v is None)
    reservation: Quote | None = None
    tool: Name | None = None
    call_id: CallId | None = None
    query_sha256: Digest | None = None
    code: Name | None = None
    usage: Usage | None = None
    returned_model: str | None = Field(
        default=None, pattern=r"^[a-zA-Z0-9._-]{1,96}$", exclude_if=lambda v: v is None
    )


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
        charges = [e.usage for e in self.events if e.kind == "response" and e.usage is not None]
        if any(e.usage is not None and e.kind != "response" for e in self.events):
            raise ValueError("Usage outside a response")
        if self.metrics.usage_known and any(
            e.kind == "response" and e.usage is None for e in self.events
        ):
            raise ValueError("Missing response usage")
        if self.metrics.usage != Usage(
            input_tokens=sum(u.input_tokens for u in charges),
            output_tokens=sum(u.output_tokens for u in charges),
            cost_microusd=sum(u.cost_microusd for u in charges),
            cost_microcny=sum(u.cost_microcny for u in charges),
        ):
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
                or self.metrics.attempts != sum(e.kind == "request" for e in self.events)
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
                if not set(names) <= specs.keys() or event.reservation is None:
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
            if r.cached_from:
                source = committed.get(r.cached_from)
                if (
                    not source
                    or source.cached_from
                    or source.query_sha256 != r.query_sha256
                    or source.result != r.result
                ):
                    raise ValueError("Invalid cache source")
            committed[key] = r
        if len(committed) != len(self.receipts) or (
            (pending or attempt) and self.status == "completed"
        ):
            raise ValueError("Unpaired calls")

"""Serial run protocol. Reconstruct dispatch eligibility without invoking a callback."""

from typing import Literal

from pydantic import Field

from nav2_triage.harness.budget import Accounting, Limits
from nav2_triage.harness.policy import Halt
from nav2_triage.harness.protocol import CallId, Count, Digest, Guidance, Name, Quote, Usage, Wire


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


_NEXT = {
    "started": {"request"},
    "request": {"response", "retry"},
    "retry": {"request"},
    "response": {"intent", "validating", "rejected"},
    "validating": {"completed", "rejected"},
    "rejected": {"request"},
    "intent": {"receipt", "cache_hit", "redispatch"},
    "redispatch": {"receipt", "redispatch"},
    "receipt": {"request"},
    "cache_hit": {"request"},
}


def validate_flow(events: tuple[Event, ...], limits: Limits) -> Accounting:
    """A failed call may end the run, but cannot authorize a subsequent action."""
    prior = events[0]
    if prior.kind != "started" or prior.step != 0:
        raise ValueError("Invalid initial step")
    account = Accounting(limits)
    corrections = 0
    for event in events[1:]:
        if event.kind in ("cancelled", "failed"):
            # Cancellation, quoting or planning can halt before the next request.
            entering_step = "request" in _NEXT[prior.kind] and prior.kind != "retry"
            if not prior.step <= event.step <= prior.step + int(entering_step):
                raise ValueError("Terminal step mismatch")
            break
        if event.kind not in _NEXT[prior.kind]:
            raise ValueError("Invalid transition in investigation")
        new_step = event.kind == "request" and prior.kind != "retry"
        if event.step != prior.step + int(new_step):
            raise ValueError("Invalid investigation step")
        if event.kind == "request":
            if not event.reservation or corrections > 1:
                raise ValueError("Unreserved request or correction limit exceeded")
            try:
                account.reserve(event.reservation)
            except Halt as exc:
                raise ValueError("Request exceeds remaining budget") from exc
        elif event.kind == "response":
            if not prior.reservation:
                raise ValueError("Missing request reservation")
            try:
                account.settle(prior.reservation, event.usage)
            except Halt as exc:
                # Preserve the actual charge on a failed provider response.
                if event.seq != len(events) - 1 or events[-1].kind != "failed":
                    raise ValueError("Continued after invalid settlement") from exc
        elif event.kind == "retry":
            if event.attempt != 1 or event.code != "not_sent":
                raise ValueError("Only a confirmed unsent request may be retried once")
        elif event.kind == "rejected":
            corrections += 1
            if not event.code or (
                corrections > 1 and (event.seq != len(events) - 1 or events[-1].kind != "failed")
            ):
                raise ValueError("Invalid correction history")
        prior = event
    return account

"""Immutable boundaries. Providers return a complete wire action, never executable objects."""

from collections.abc import Callable
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

Name = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
CallId = Annotated[str, Field(pattern=r"^[0-9a-f]{32}:[1-8]:0$")]
Ns = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,19})$")]
Count = Annotated[int, Field(ge=0)]
Clock = Callable[[], int]
Cancelled = Callable[[], bool]


class Wire(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, revalidate_instances="always"
    )


class Scope(Wire):
    recording_id: Digest
    start_ns: Ns
    end_ns: Ns


class Inspect(Wire):
    kind: Literal["inspect"]
    tool: Name
    arguments: Scope


class Citation(Wire):
    call_id: CallId
    evidence_ids: tuple[Digest, ...] = Field(max_length=16)


class Submit(Wire):
    kind: Literal["submit"]
    verdict: Name
    citations: tuple[Citation, ...] = Field(max_length=6)


class Collect(Wire):
    kind: Literal["collect"]
    need: Name
    citations: tuple[Citation, ...] = Field(max_length=6)


Final = Submit | Collect
Action = Annotated[Inspect | Submit | Collect, Field(discriminator="kind")]
ACTIONS = TypeAdapter(Action)


class CacheScope(Wire):
    plugin: Name
    plugin_version: Annotated[str, Field(pattern=r"^[0-9]+(?:\.[0-9]+){0,2}$")]
    rules_sha256: Digest


class ToolSpec(Wire):
    name: Name
    version: Literal["1"] = "1"
    permission: Literal["read_snapshot"] = "read_snapshot"
    requires: tuple[Name, ...] = ()
    max_bytes: int = Field(default=4096, ge=1, le=4096)
    timeout_ms: int = Field(default=5000, ge=1, le=5000)


class Fact(Wire):
    name: Name
    value: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.:-]{1,96}$")]


class Result(Wire):
    status: Literal["ok", "partial", "no_data"]
    facts: tuple[Fact, ...] = Field(max_length=32)
    evidence_ids: tuple[Digest, ...] = Field(max_length=16)
    quality_flags: tuple[Name, ...] = Field(default=(), max_length=16)

    def get(self, name: str) -> str | None:
        return next((f.value for f in self.facts if f.name == name), None)


class Receipt(Wire):
    call_id: CallId
    tool: Name
    query_sha256: Digest
    result: Result
    elapsed_ms: Count
    cached_from: CallId | None = None


class Candidate(Wire):
    name: Name
    status: Name
    signal: Name
    references: tuple[Annotated[int, Field(ge=1, le=6)], ...] = Field(max_length=6)


class Option(Wire):
    tool: Name
    reason: Name
    executions: Literal[1] = 1
    timeout_ms: int = Field(ge=1, le=5000)


class Guidance(Wire):
    """Host-authored advice. A recommendation never grants a tool permission."""

    policy: Name
    tools_left: int = Field(ge=0, le=6)
    steps_left: int = Field(ge=1, le=8)
    candidates: tuple[Candidate, ...] = Field(max_length=8)
    options: tuple[Option, ...] = Field(max_length=12)


Planner = Callable[[tuple[ToolSpec, ...], tuple[Receipt, ...], int, int], Guidance]


class Context(Wire):
    version: Literal["1"] = "1"
    step: int
    scope: Scope
    tools: tuple[ToolSpec, ...]
    receipts: tuple[Receipt, ...]
    feedback: Name | None
    output_limit: Count
    guidance: Guidance | None = Field(default=None, exclude_if=lambda v: v is None)


class Quote(Wire):
    """Conservative upper bounds before sending one request, including retry attempts."""

    input_tokens: Count
    cost_microusd: Count
    cost_microcny: Count = Field(default=0, exclude_if=lambda v: v == 0)


class Usage(Wire):
    input_tokens: Count
    output_tokens: Count
    cost_microusd: Count
    cost_microcny: Count = Field(default=0, exclude_if=lambda v: v == 0)


class Reply(Wire):
    refused: bool = False
    content: str
    usage: Usage | None
    complete: bool = True
    returned_model: Annotated[str, Field(pattern=r"^[a-zA-Z0-9._-]{1,96}$")] | None = None


class ProviderFailure(Exception):
    """An attempted request without a reliable settlement. Never include provider text."""

    def __init__(
        self,
        code: Literal[
            "provider_auth",
            "provider_quota",
            "provider_busy",
            "provider_unavailable",
            "provider_protocol",
            "provider_timeout",
            "provider_rejected",
        ],
    ):
        self.code = code
        super().__init__(code)


class NotSent(Exception):
    """Retryable only when the adapter knows that no request was transmitted."""


class Model(Protocol):
    @property
    def model_id(self) -> str: ...
    @property
    def accounting(self) -> Literal["offline_bytes", "provider_tokens"]: ...

    def quote(self, context: Context) -> Quote: ...
    def respond(self, context: Context, *, timeout_ms: int) -> Reply: ...


class Handler(Protocol):
    def __call__(self, scope: Scope) -> Result: ...


class Rejection(Wire):
    code: Name


class Verifier[T](Protocol):
    def __call__(self, action: Final, receipts: tuple[Receipt, ...]) -> T | Rejection:
        """The domain returns a trusted decision or a bounded correction code."""
        ...

"""One ledger per run. Reservations precede dispatch, actual usage settles each attempt."""

from pydantic import Field

from nav2_triage.harness.policy import Halt
from nav2_triage.harness.protocol import Cancelled, Clock, Count, Quote, Usage, Wire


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


class Accounting:
    """The live runner and offline trace validator apply the same per-attempt bounds."""

    def __init__(self, limits: Limits):
        self.limits = limits
        self.usage = Usage(input_tokens=0, output_tokens=0, cost_microusd=0)
        self.known = True
        self.attempts = 0

    def reserve(self, quote: Quote) -> None:
        used = self.usage
        if (
            used.input_tokens + used.output_tokens + quote.input_tokens + self.limits.output_tokens
            > self.limits.tokens
        ):
            raise Halt("token_limit")
        if (
            used.cost_microusd + quote.cost_microusd > self.limits.cost_microusd
            or used.cost_microcny + quote.cost_microcny > self.limits.cost_microcny
        ):
            raise Halt("cost_limit")
        self.attempts += 1

    def settle(self, quote: Quote, charge: Usage | None) -> None:
        if charge is None:
            self.known = False
            raise Halt("usage_unknown")
        used = self.usage
        self.usage = Usage(
            input_tokens=used.input_tokens + charge.input_tokens,
            output_tokens=used.output_tokens + charge.output_tokens,
            cost_microusd=used.cost_microusd + charge.cost_microusd,
            cost_microcny=used.cost_microcny + charge.cost_microcny,
        )
        if (
            charge.input_tokens > quote.input_tokens
            or charge.output_tokens > self.limits.output_tokens
            or charge.cost_microusd > quote.cost_microusd
            or charge.cost_microcny > quote.cost_microcny
        ):
            raise Halt("reservation_exceeded")


class Budget(Accounting):
    def __init__(self, limits: Limits, clock: Clock, cancelled: Cancelled) -> None:
        super().__init__(limits)
        self.clock = clock
        self.cancelled = cancelled
        self.start = clock()
        self.prior_ms = 0
        self.executions = 0

    def elapsed(self) -> int:
        return self.elapsed_us() // 1000

    def elapsed_us(self) -> int:
        return self.prior_ms * 1000 + (self.clock() - self.start) // 1000

    def remaining(self) -> int:
        if self.cancelled():
            raise Halt("cancelled")
        left = self.limits.wall_ms - self.elapsed()
        if left <= 0:
            raise Halt("wall_limit")
        return left

    def reserve(self, quote: Quote) -> None:
        self.remaining()
        super().reserve(quote)

    def tool(self, count: int = 1) -> None:
        """Single writer reserves the entire group before any worker starts."""
        self.remaining()
        if count < 1 or self.executions + count > self.limits.tools:
            raise Halt("tool_limit")
        self.executions += count

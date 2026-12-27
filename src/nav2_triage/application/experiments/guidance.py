"""Evidence-limited planning. Only typed observations cross the model boundary."""

import json
import time
from typing import Literal, Protocol, Self

from pydantic import Field, model_validator

from nav2_triage.application.experiments.feedback import HypothesisReview
from nav2_triage.application.experiments.navigation import MissionReceipt
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest
from nav2_triage.harness.protocol import ProviderFailure, Reply, Usage

type Threshold = Literal[400, 500, 700, 800]
type Choice = Literal[
    "test_stamp",
    "test_delivery",
    "compare_default",
    "compare_alternate",
    "collect_headers",
    "collect_transport",
    "inspect_motion",
    "inspect_sources",
    "repeat_build",
]
type Hypothesis = Literal["frozen_stamp", "delivery_loss"]
type Phase = Literal["hypothesis", "contrast", "followup"]


class PlannerSpec(Contract):
    provider: Literal["offline", "deepseek", "qwen"]
    model: str
    endpoint: str
    policy_sha256: Digest
    calls: Literal[3] = 3
    input_limit: Literal[4096] = 4096
    output_limit: Literal[256] = 256
    max_microcny: Literal[0, 30720]
    timeout_ms: Literal[12000] = 12000

    @model_validator(mode="after")
    def budget(self) -> Self:
        if (self.provider == "offline") != (self.max_microcny == 0):
            raise ValueError("Invalid planner budget")
        return self


class Reading(Contract):
    threshold_ms: Threshold
    passed: bool
    freeze_ms: int | None
    blackout_ms: int | None
    forwarded: int | None
    headers: int | None


class Observation(Contract):
    phase: Phase
    timeout_ms: Threshold
    default_ms: Threshold
    alternate_ms: Threshold
    age_ms: int
    adjusted_ms: int
    hypothesis: Hypothesis | None
    measurements: tuple[Reading, ...]
    outcome: Literal["consistent", "conflict", "inconclusive"] | None
    allowed: tuple[Choice, ...]
    references: tuple[int, ...]


class Selection(Contract):
    choice: Choice
    references: tuple[int, ...] = Field(min_length=1, max_length=3)


class PlanningDecision(Contract):
    observation: Observation
    observation_sha256: Digest
    selection: Selection | None
    issue: str | None
    elapsed_ms: int = Field(ge=0)
    usage: Usage | None
    reserved_microcny: int = Field(ge=0)
    charged_microcny: int = Field(ge=0)


class Planner(Protocol):
    @property
    def spec(self) -> PlannerSpec: ...
    def respond(self, obs: Observation) -> Reply: ...


def alternative(default: Threshold) -> Threshold:
    if default == 800:
        return 700
    if default == 700:
        return 800
    if default == 500:
        return 400
    return 500


def selected(
    pair: tuple[Threshold, Threshold], steps: tuple[PlanningDecision, ...]
) -> tuple[Threshold, Threshold]:
    if len(steps) >= 2 and steps[1].selection and steps[1].selection.choice == "compare_alternate":
        return pair[0], alternative(pair[1])
    return pair


def reading(threshold: Threshold, receipt: MissionReceipt) -> Reading:
    fields = {s.phase: s for s in receipt.segments}
    freeze = fields.get("freeze")
    blackout = fields.get("blackout")
    return Reading(
        threshold_ms=threshold,
        passed=receipt.status == "passed",
        freeze_ms=freeze.reaction_ms if freeze else None,
        blackout_ms=blackout.reaction_ms if blackout else None,
        forwarded=freeze.delivered if freeze else None,
        headers=freeze.headers if freeze else None,
    )


def observe(
    basis: HypothesisReview,
    pair: tuple[Threshold, Threshold],
    steps: tuple[PlanningDecision, ...],
    receipts: tuple[MissionReceipt, ...],
    outcome: Literal["consistent", "conflict", "inconclusive"] | None = None,
    changed: bool = False,
) -> Observation:
    if (
        not basis.anchor
        or basis.adjusted_age_ns is None
        or len(steps) != len(receipts)
        or len(steps) > 2
    ):
        raise ValueError("Invalid planning phase")
    used = selected(pair, steps)
    rows = tuple(reading(used[i], row) for i, row in enumerate(receipts))
    hypothesis: Hypothesis | None = None
    allowed: tuple[Choice, ...] = (
        "test_stamp",
        "test_delivery",
        "collect_headers",
        "collect_transport",
    )
    phase: Phase = "hypothesis"
    if steps:
        first = steps[0].selection
        if not first or first.choice not in ("test_stamp", "test_delivery"):
            raise ValueError("Missing test decision")
        hypothesis = "frozen_stamp" if first.choice == "test_stamp" else "delivery_loss"
        phase = "contrast"
        row = rows[0]
        if (
            not row.passed
            or row.freeze_ms is None
            or row.blackout_ms is None
            or row.headers != 1
            or not row.forwarded
        ):
            allowed = ("inspect_motion", "collect_headers")
        else:
            allowed = (
                "compare_default",
                "compare_alternate",
                "collect_headers",
                "collect_transport",
            )
    if len(steps) == 2:
        phase = "followup"
        if outcome == "consistent":
            allowed = ("collect_headers", "collect_transport")
        elif outcome == "conflict":
            allowed = ("inspect_sources", "collect_transport")
        elif outcome == "inconclusive":
            allowed = ("repeat_build",) if changed else ("inspect_motion",)
        else:
            raise ValueError("Missing independent verdict")
    return Observation(
        phase=phase,
        timeout_ms=pair[0],
        default_ms=pair[1],
        alternate_ms=alternative(pair[1]),
        age_ms=int(basis.anchor.observed_age_ns) // 1_000_000,
        adjusted_ms=int(basis.adjusted_age_ns) // 1_000_000,
        hypothesis=hypothesis,
        measurements=rows,
        outcome=outcome,
        allowed=allowed,
        references=tuple(range(1, len(rows) + 2)),
    )


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate field")
    return result


def decide(
    planner: Planner, obs: Observation, previous: tuple[PlanningDecision, ...]
) -> PlanningDecision:
    spec = planner.spec
    reserve = 0 if spec.provider == "offline" else 10240
    started = time.monotonic()
    usage: Usage | None = None
    choice: Selection | None = None
    issue = None
    try:
        if (
            len(previous) >= spec.calls
            or sum(d.charged_microcny for d in previous) + reserve > spec.max_microcny
        ):
            raise ProviderFailure("provider_quota")
        reply = planner.respond(obs)
        usage = reply.usage
        if (time.monotonic() - started) * 1000 > spec.timeout_ms:
            raise ProviderFailure("provider_timeout")
        if spec.provider != "offline" and (
            usage is None
            or usage.input_tokens > spec.input_limit
            or usage.output_tokens > spec.output_limit
            or usage.cost_microcny > reserve
            or usage.cost_microcny != usage.input_tokens * 2 + usage.output_tokens * 8
        ):
            raise ProviderFailure("provider_protocol")
        if reply.refused or not reply.complete or len(reply.content) > 1024:
            raise ValueError("Incomplete selection")
        json.loads(reply.content, object_pairs_hook=_unique)
        selection = Selection.model_validate_json(reply.content)
        if selection.choice not in obs.allowed or selection.references != obs.references:
            raise ValueError("Unauthorized decision")
        choice = selection
    except ProviderFailure as exc:
        issue = exc.code
    except (ValueError, RecursionError):
        issue = "invalid_decision"
    except Exception:
        issue = "planner_error"
    return PlanningDecision(
        observation=obs,
        observation_sha256=fingerprint(obs),
        selection=choice,
        issue=issue,
        elapsed_ms=round((time.monotonic() - started) * 1000),
        usage=usage,
        reserved_microcny=reserve,
        charged_microcny=usage.cost_microcny if usage else reserve,
    )

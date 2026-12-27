"""Bounded experiment selection and feedback. No IO or executable tool input."""

from typing import Literal, Protocol, Self

from pydantic import Field, model_validator

from nav2_triage.application.experiments.feedback import HypothesisReview
from nav2_triage.application.experiments.guidance import (
    PlannerSpec,
    PlanningDecision,
    Threshold,
    observe,
    selected,
)
from nav2_triage.application.experiments.navigation import MissionPlan, MissionReceipt, eligible
from nav2_triage.application.ports import InputError
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest, RunId
from nav2_triage.domain.motion import Kinematics

type State = Literal[
    "queued",
    "running",
    "pausing",
    "paused",
    "cancelling",
    "cancelled",
    "completed",
    "failed",
    "planning",
    "needs_evidence",
]
type Action = Literal["guide", "approve", "pause", "resume", "cancel"]
type Timeout = Literal[400, 500, 700, 800]
MAX_ATTEMPTS = 2


class ScenarioProfile(Protocol):
    """Trusted simulation capability, selected at composition time."""

    @property
    def kinematics(self) -> Kinematics: ...
    def thresholds(self, basis: HypothesisReview) -> tuple[Timeout, Timeout]: ...
    def mission(self, basis: HypothesisReview, timeout: Timeout) -> MissionPlan: ...


class DifferentialCorridor:
    kinematics: Kinematics = "differential"

    def thresholds(self, basis: HypothesisReview) -> tuple[Timeout, Timeout]:
        pairs: dict[int, tuple[Timeout, Timeout]] = {
            400: (400, 700),
            500: (500, 800),
            700: (700, 400),
            800: (800, 500),
        }
        ns = int(basis.timeout_ns)
        if ns % 1_000_000 or ns // 1_000_000 not in pairs:
            raise InputError("unsupported_threshold", "No qualified pair for this threshold")
        return pairs[ns // 1_000_000]

    def mission(self, basis: HypothesisReview, timeout: Timeout) -> MissionPlan:
        return MissionPlan(basis=basis, timeout_ms=timeout)


PROFILES: dict[str, ScenarioProfile] = {"corridor_diff_drive": DifferentialCorridor()}


class PairPlan(Contract):
    schema_version: Literal["navigation-pair/v1"] = "navigation-pair/v1"
    advisor: PlannerSpec | None = Field(default=None, exclude_if=lambda v: v is None)
    case_id: RunId
    basis: HypothesisReview
    profile: Literal["corridor_diff_drive"] = "corridor_diff_drive"
    template: Literal["increase_timeout", "decrease_timeout"]
    thresholds_ms: tuple[Timeout, Timeout]
    runner_sha256: Digest
    max_attempts_per_round: Literal[2] = 2
    wall_seconds_per_attempt: Literal[160] = 160

    @model_validator(mode="after")
    def validate_strategy(self) -> Self:
        a, b = self.thresholds_ms
        try:
            expected = PROFILES[self.profile].thresholds(self.basis)
        except InputError as exc:
            raise ValueError("Unsupported profile") from exc
        if (
            not eligible(self.basis)
            or expected != self.thresholds_ms
            or (a < b) != (self.template == "increase_timeout")
        ):
            raise ValueError("Inconsistent navigation pair")
        return self

    def digest(self) -> str:
        return fingerprint(self)

    def mission(self, index: int) -> MissionPlan:
        return PROFILES[self.profile].mission(self.basis, self.thresholds_ms[index])


class Finding(Contract):
    assessment: Literal["consistent", "conflict", "inconclusive"]
    reason: Literal[
        "latency_tracks_threshold", "latency_mismatch", "mission_regression", "environment_changed"
    ]
    next_check: Literal[
        "verify_device_timestamps", "inspect_other_sources", "review_motion", "repeat_same_build"
    ]
    freeze_delta_ms: int | None = None
    blackout_delta_ms: int | None = None
    root_cause_verified: Literal[False] = False
    scope: Literal["simulation_only"] = "simulation_only"


class Round(Contract):
    attempt: int = Field(ge=1, le=MAX_ATTEMPTS)
    receipt: MissionReceipt
    controls_sha256: Digest


class Campaign(Contract):
    plan: PairPlan
    plan_sha256: Digest
    sequence: int = Field(ge=1)
    state: State
    attempts: tuple[int, int] = (0, 0)
    rounds: tuple[Round, ...] = Field(default=(), max_length=2)
    issue: str | None = None
    finding: Finding | None = None
    decisions: tuple[PlanningDecision, ...] = Field(default=(), max_length=3)
    pending_microcny: Literal[0, 10240] = 0

    def thresholds(self) -> tuple[Threshold, Threshold]:
        return selected(self.plan.thresholds_ms, self.decisions)

    def mission(self, index: int) -> MissionPlan:
        return PROFILES[self.plan.profile].mission(self.plan.basis, self.thresholds()[index])

    def needs_decision(self) -> bool:
        return self.plan.advisor is not None and len(self.rounds) == len(self.decisions)

    def _validate_trace(self) -> None:
        spec = self.plan.advisor
        if not spec:
            if (
                self.pending_microcny
                or self.decisions
                or self.state in ("planning", "needs_evidence")
            ):
                raise ValueError("Fixed campaigns cannot use an advisor")
            return
        if self.pending_microcny and (
            spec.provider == "offline"
            or not self.needs_decision()
            or (self.state not in ("planning", "cancelling") and self.issue != "decision_unsettled")
        ):
            raise ValueError("Unexpected reservation")
        if not len(self.rounds) <= len(self.decisions) <= len(self.rounds) + 1:
            raise ValueError("Invalid decision order")
        for i, event in enumerate(self.decisions):
            obs = observe(
                self.plan.basis,
                self.plan.thresholds_ms,
                self.decisions[:i],
                tuple(r.receipt for r in self.rounds[:i]),
                self.finding.assessment if i == 2 and self.finding else None,
                bool(i == 2 and self.finding and self.finding.reason == "environment_changed"),
            )
            if event.observation != obs or fingerprint(obs) != event.observation_sha256:
                raise ValueError("Decision evidence mismatch")
            action = event.selection
            if action:
                if (
                    action.choice not in obs.allowed
                    or action.references != obs.references
                    or event.issue
                ):
                    raise ValueError("Unapproved decision")
            elif not event.issue or self.state not in ("failed", "cancelled"):
                raise ValueError("Unresolved model response")
            if i < len(self.rounds) and (
                not action
                or action.choice
                not in ("test_stamp", "test_delivery", "compare_default", "compare_alternate")
            ):
                raise ValueError("Missing authorization for a round")
            reserve = 0 if spec.provider == "offline" else 10240
            if event.reserved_microcny != reserve or event.charged_microcny != (
                event.usage.cost_microcny if event.usage else reserve
            ):
                raise ValueError("Accounting mismatch")
            if (
                action
                and spec.provider != "offline"
                and (
                    not event.usage
                    or event.charged_microcny > reserve
                    or event.usage.input_tokens > spec.input_limit
                    or event.usage.output_tokens > spec.output_limit
                    or event.charged_microcny
                    != event.usage.input_tokens * 2 + event.usage.output_tokens * 8
                    or event.elapsed_ms > spec.timeout_ms
                )
            ):
                raise ValueError("Missing model usage")
        if self.state == "completed" and len(self.decisions) != 3:
            raise ValueError("Missing final decision")
        if self.state == "running" and (len(self.rounds) >= 2 or self.needs_decision()):
            raise ValueError("Missing planning decision")
        if self.state == "needs_evidence" and (
            len(self.rounds) >= 2
            or self.needs_decision()
            or not self.decisions[-1].selection
            or self.decisions[-1].selection.choice
            not in ("collect_headers", "collect_transport", "inspect_motion")
        ):
            raise ValueError("Missing evidence request")
        if self.state == "planning" and not self.needs_decision():
            raise ValueError("Duplicate planning step")
        if len(self.decisions) > len(self.rounds) and len(self.rounds) < 2:
            last = self.decisions[-1].selection
            if (
                last
                and last.choice
                not in ("test_stamp", "test_delivery", "compare_default", "compare_alternate")
                and self.state not in ("needs_evidence", "cancelled")
            ):
                raise ValueError("Evidence request must stop dispatch")

    @model_validator(mode="after")
    def bound(self) -> Self:
        if self.plan_sha256 != fingerprint(self.plan) or any(
            not 0 <= n <= MAX_ATTEMPTS for n in self.attempts
        ):
            raise ValueError("Plan or budget mismatch")
        if any(r.attempt != self.attempts[i] for i, r in enumerate(self.rounds)):
            raise ValueError("Invalid round reference")
        self._validate_trace()
        if self.state == "completed" and len(self.rounds) != 2:
            raise ValueError("Missing rounds")
        if len(self.rounds) == 2:
            if (self.state != "completed" and not self.plan.advisor) or self.finding != interpret(
                self.plan, self.rounds[0], self.rounds[1], self.thresholds()
            ):
                raise ValueError("Invalid feedback")
        elif self.finding:
            raise ValueError("Premature feedback")
        return self


class CampaignView(Contract):
    guided: PairPlan | None = None
    guided_sha256: Digest | None = None
    proposal: PairPlan | None
    plan_sha256: Digest | None
    job: Campaign | None


def select_pair(
    case_id: str, basis: HypothesisReview, runner_sha256: str, advisor: PlannerSpec | None = None
) -> PairPlan:
    if not eligible(basis):
        raise InputError("unverified_control", "No supported hypothesis")
    # Only compare explicitly qualified presets. Never extrapolate a field setting.
    pair = PROFILES["corridor_diff_drive"].thresholds(basis)
    return PairPlan(
        advisor=advisor,
        case_id=case_id,
        basis=basis,
        runner_sha256=runner_sha256,
        template="increase_timeout" if pair[0] < pair[1] else "decrease_timeout",
        thresholds_ms=pair,
    )


def interpret(
    plan: PairPlan, a: Round, b: Round, thresholds: tuple[Threshold, Threshold] | None = None
) -> Finding:
    if a.receipt.recording_sha256 == b.receipt.recording_sha256:
        raise InputError("invalid_output", "Each round requires an independent recording")
    if a.controls_sha256 != b.controls_sha256:
        return Finding(
            assessment="inconclusive", reason="environment_changed", next_check="repeat_same_build"
        )
    if a.receipt.status != "passed" or b.receipt.status != "passed":
        return Finding(
            assessment="inconclusive", reason="mission_regression", next_check="review_motion"
        )

    def latency(row: Round, name: str) -> int:
        values = [s.reaction_ms for s in row.receipt.segments if s.phase == name]
        if len(values) != 1 or values[0] is None:
            raise InputError("invalid_output", "Expected one measured transition")
        return values[0]

    freeze = latency(b, "freeze") - latency(a, "freeze")
    loss = latency(b, "blackout") - latency(a, "blackout")
    low, high = thresholds or plan.thresholds_ms
    expected = high - low
    consistent = all(abs(ms - expected) <= 160 for ms in (freeze, loss))
    return Finding(
        assessment="consistent" if consistent else "conflict",
        reason="latency_tracks_threshold" if consistent else "latency_mismatch",
        next_check="verify_device_timestamps" if consistent else "inspect_other_sources",
        freeze_delta_ms=freeze,
        blackout_delta_ms=loss,
    )

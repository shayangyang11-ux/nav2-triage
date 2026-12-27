"""Fixed batch-stamp defect fixture. A bench worker only receives the input side."""

from collections.abc import Mapping
from itertools import batched
from typing import Literal

from nav2_triage.application.experiments.bench import AdapterRecord, MotionTrace
from nav2_triage.application.experiments.contracts import TimingInput
from nav2_triage.application.experiments.simulation import SimulationPlan, Trial, plan
from nav2_triage.application.experiments.suite import TimingSuite
from nav2_triage.application.ports import InputError
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract


class Stimulus(Contract):
    timing: TimingInput
    probes_ns: tuple[str, str]
    batches: tuple[int, ...]
    obstacle: bool


class AdapterInput(Contract):
    adapter: Literal["before", "after"]
    stimulus: Stimulus

    def payload(self) -> dict[str, object]:
        return {"adapter": self.adapter, **self.stimulus.model_dump(mode="json")}


def repair_plan(suite: TimingSuite) -> SimulationPlan:
    base = plan(suite)
    if len(base.trials) > 20:
        raise InputError("repair_budget", "Limit adapter comparisons to five recovery cases")
    trials: list[Trial] = []
    for original, candidate, normal, blackout in batched(base.trials, 4):
        # Replaying genuinely old frames must still stop, even with continuous arrivals.
        delayed = original.model_copy(update={"arm": "delayed"})
        obstacle = normal.model_copy(update={"arm": "obstacle", "expected": "obstacle_stop"})
        trials.extend((original, candidate, normal, blackout, delayed, obstacle))
    return SimulationPlan(suite_sha256=base.suite_sha256, trials=tuple(trials))


def adapter_inputs(schedule: SimulationPlan) -> tuple[AdapterInput, ...]:
    inputs: list[AdapterInput] = []
    for group in batched(schedule.trials, 6):
        if (
            tuple(t.arm for t in group)
            != ("original", "candidate", "normal", "blackout", "delayed", "obstacle")
            or len({t.case for t in group}) != 1
        ):
            raise InputError("invalid_batch", "Expected a complete ordered repair comparison")
        original, candidate, *controls = group
        # Model a packet batch for each run of repeated headers. The acquisition clock
        # is synthetic, reconstructed at the first transport lag of each batch.
        batches: list[int] = []
        previous = None
        for (t, old), (arrival, acquired) in zip(
            original.timing.scans, candidate.timing.scans, strict=True
        ):
            if t != arrival or (old != previous and old != acquired):
                raise InputError("invalid_batch", "Unmatched batch start")
            batches.append(len(batches) if previous != old else batches[-1])
            previous = old
        paired = Stimulus(
            timing=candidate.timing,
            probes_ns=original.probes_ns,
            batches=tuple(batches),
            obstacle=False,
        )
        inputs.append(AdapterInput(adapter="before", stimulus=paired))
        inputs.append(AdapterInput(adapter="after", stimulus=paired))
        for trial in controls:
            inputs.append(
                AdapterInput(
                    adapter="after",
                    stimulus=Stimulus(
                        timing=trial.timing,
                        probes_ns=trial.probes_ns,
                        batches=tuple(range(len(trial.timing.scans))),
                        obstacle=trial.arm == "obstacle",
                    ),
                )
            )
    return tuple(inputs)


def check_adapters(
    schedule: SimulationPlan, traces: tuple[MotionTrace, ...], sources: Mapping[str, str]
) -> None:
    if len(traces) != len(schedule.trials) or sources["before"] == sources["after"]:
        raise InputError("adapter_mismatch", "Expected distinct adapter sources")
    for i, (data, trace) in enumerate(zip(adapter_inputs(schedule), traces, strict=True)):
        expected = AdapterRecord(
            revision=data.adapter,
            source_sha256=sources[data.adapter],
            stimulus_sha256=fingerprint(data.stimulus),
        )
        if trace.adapter != expected:
            raise InputError("adapter_mismatch", "Adapter or input differs from approval")
        if (
            trace.params != traces[i - i % 6].params
            or trace.params.get("Guard.type") != "circle"
            or trace.params.get("Guard.action_type") != "stop"
            or trace.params.get("Guard.radius") != 0.15
            or trace.params.get("Guard.min_points") != 1
            or trace.params.get("polygons") != ["Guard"]
        ):
            raise InputError("guard_changed", "Inconsistent collision monitor settings")

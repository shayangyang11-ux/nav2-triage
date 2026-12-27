"""One definition of the four input arms for local and external experiments."""

from typing import Literal

from nav2_triage.application.experiments.comparison import advance_repeats
from nav2_triage.application.experiments.contracts import TimingInput
from nav2_triage.application.ports import InputError

Arm = Literal["original", "candidate", "normal", "blackout"]


def timelines(data: TimingInput) -> dict[Arm, TimingInput]:
    adjusted, _, regressed = advance_repeats(data)
    if regressed:
        raise InputError("clock_regression", "Cannot interpret a backwards clock")
    ticks = range(int(data.window.start_ns), int(data.window.end_ns), data.tick_ms * 1_000_000)
    normal = tuple((str(t), str(t)) for t in ticks)
    return {
        "original": data,
        "candidate": adjusted,
        "normal": data.model_copy(update={"scans": normal}),
        "blackout": data.model_copy(update={"scans": normal[:1]}),
    }

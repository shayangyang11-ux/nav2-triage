"""Finite stop explanations for synchronized, single-source collision-monitor probes."""

from collections.abc import Mapping
from dataclasses import dataclass
from itertools import combinations

BASE = ("command", "motion", "monitor", "scan")
INPUT = "ingress"
SOURCES = (*BASE, INPUT)
# Only asserted columns are mandatory. No vote counting across correlated measurements.
PROFILES: dict[str, dict[str, str]] = {
    "forward": dict(command="pass", motion="moving", monitor="clear", scan="fresh"),
    "guard_stop": dict(command="blocked", motion="still", monitor="guard", scan="near"),
    "arrival_gap": dict(command="blocked", motion="still", monitor="invalid", scan="gap"),
    "stamp_changed": dict(
        command="blocked",
        motion="still",
        monitor="invalid",
        scan="expired",
        ingress="fresh_changed",
    ),
    "already_old": dict(
        command="blocked",
        motion="still",
        monitor="invalid",
        scan="expired",
        ingress="old_preserved",
    ),
}


@dataclass(frozen=True, slots=True)
class Assessment:
    remaining: tuple[str, ...]
    required: tuple[str, ...]
    conflicts: tuple[tuple[str, ...], ...]

    @property
    def decision(self) -> str:
        if self.conflicts:
            return "review_conflict"
        if self.required:
            return "collect_evidence"
        if len(self.remaining) != 1:
            raise ValueError("Underspecified stop evidence policy")
        return self.remaining[0]


def compatible(facts: Mapping[str, str]) -> tuple[str, ...]:
    return tuple(
        name
        for name, profile in PROFILES.items()
        if all(key not in profile or profile[key] == value for key, value in facts.items())
    )


def assess(facts: Mapping[str, str]) -> Assessment:
    if not facts.keys() <= set(SOURCES):
        raise ValueError("Unknown source")
    remaining = compatible(facts)
    if remaining:
        # Only request what every surviving explanation needs at this stage.
        required = tuple(
            key
            for key in SOURCES
            if key not in facts and all(key in PROFILES[name] for name in remaining)
        )
        return Assessment(remaining, required, ())
    # Inclusion-minimal incompatible subsets, not a guess at which source is wrong.
    cores: list[tuple[str, ...]] = []
    keys = [k for k in SOURCES if k in facts]
    for size in range(1, len(keys) + 1):
        for group in combinations(keys, size):
            if any(set(c) <= set(group) for c in cores):
                continue
            if not compatible({key: facts[key] for key in group}):
                cores.append(group)
    return Assessment((), (), tuple(cores))


def prioritize(state: Assessment, available: set[str]) -> tuple[str, ...]:
    """Prefer a check that minimizes the largest surviving group, with stable ties."""

    def largest(key: str) -> int:
        values = [PROFILES[name][key] for name in state.remaining]
        return max(values.count(value) for value in values)

    return tuple(sorted((key for key in state.required if key in available), key=largest))

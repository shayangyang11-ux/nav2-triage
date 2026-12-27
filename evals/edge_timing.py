"""Evaluate event detection separately from one-shot retention, using external labels."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from edge.timing import MS, TimingWatch


@dataclass(frozen=True)
class Label:
    kind: Literal["header_repeated", "arrival_gap"]
    start_ms: int
    end_ms: int
    response_ms: int | None = None


@dataclass(frozen=True)
class Alert:
    kind: str
    at_ms: int


@dataclass(frozen=True)
class Match:
    label: Label
    alert: Alert | None
    delay_ms: int | None
    response_in_window: bool | None
    onset_and_response: bool | None
    in_first_window: bool | None


@dataclass(frozen=True)
class Score:
    events: tuple[Match, ...]
    false_alarms: tuple[Alert, ...]
    first_trigger: Alert | None


def replay(
    frames: Iterable[tuple[int, int]],
    start_ms: int,
    end_ms: int,
    *,
    repeat_ms: int,
    silence_ms: int | None,
    poll_ms: int = 100,
) -> list[Alert]:
    """Header times and arrivals only. Never look at the schedule or monitor feedback."""
    if poll_ms < 1 or not 0 <= start_ms < end_ms:
        raise ValueError("Invalid replay clock")
    watch = TimingWatch(repeat_ms, silence_ms)
    result: list[Alert] = []
    poll_at = start_ms

    def advance(until: int) -> None:
        nonlocal poll_at
        while poll_at < until:
            if cause := watch.poll(poll_at * MS):
                result.append(Alert(cause, poll_at))
            poll_at += poll_ms

    for at, stamp in frames:
        if not start_ms <= at < end_ms:
            raise ValueError("Arrival outside replay")
        advance(at)
        if cause := watch.poll(at * MS):
            result.append(Alert(cause, at))
        if cause := watch.receive(at * MS, stamp * MS):
            result.append(Alert(cause, at))
        poll_at = at + poll_ms
    advance(end_ms)
    return result


def score(
    labels: Sequence[Label],
    alerts: Sequence[Alert],
    start_ms: int,
    end_ms: int,
    *,
    pre_ms: int,
    post_ms: int,
) -> Score:
    """One-to-one, same-kind matching on independently labelled half-open intervals."""
    if pre_ms < 1 or post_ms < 1 or not 0 <= start_ms < end_ms:
        raise ValueError("Invalid evaluation window")
    last = start_ms
    for alert in alerts:
        if not last <= alert.at_ms < end_ms:
            raise ValueError("Invalid alert order or time")
        last = alert.at_ms
    # A false alarm can also consume the only available recording window.
    first = alerts[0] if alerts else None
    unused = list(alerts)
    matches = []
    last = start_ms
    for label in labels:
        if not last <= label.start_ms < label.end_ms <= end_ms or (
            label.response_ms is not None and not label.start_ms <= label.response_ms < label.end_ms
        ):
            raise ValueError("Invalid or overlapping labels")
        last = label.end_ms
        hit = next(
            (
                a
                for a in unused
                if label.start_ms <= a.at_ms < label.end_ms and a.kind == label.kind
            ),
            None,
        )
        covered = None
        if hit:
            unused.remove(hit)
            if label.response_ms is not None:
                covered = hit.at_ms - pre_ms <= label.response_ms < hit.at_ms + post_ms
        both = (
            None
            if covered is None
            else bool(covered and hit and hit.at_ms - pre_ms <= label.start_ms)
        )
        retained = None
        if label.response_ms is not None:
            retained = (
                first is not None
                and first.at_ms - pre_ms <= label.start_ms
                and label.response_ms < first.at_ms + post_ms
            )
        matches.append(
            Match(label, hit, hit.at_ms - label.start_ms if hit else None, covered, both, retained)
        )
    return Score(tuple(matches), tuple(unused), first)

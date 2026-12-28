"""Synthetic callback fixtures only. No project checkout or provider-supplied code is loaded."""

import inspect
from dataclasses import asdict, dataclass
from hashlib import sha256
from typing import NamedTuple

from nav2_triage.application.stop_inquiry import digest


class Sample(NamedTuple):
    stamp: int
    arrival: int
    previous: int
    batch: bool
    retry: bool


NOW = 2050
LIMIT = 500
SAMPLES = {
    "steady": Sample(1930, 2040, 1830, False, False),
    "edge": Sample(1550, 2040, 1450, False, False),
    "batch": Sample(1920, 2040, 1340, True, False),
    "retry": Sample(1350, 2040, 1250, False, True),
    "late": Sample(1400, 2040, 1300, False, False),
}


def project(packet, options):
    stamp = packet.stamp
    elapsed = packet.arrival - stamp
    bucket = stamp // 100
    if options.compact:
        stamp = bucket * 100
    return stamp, elapsed


def publish(packet, options):
    stamp = packet.stamp
    elapsed = packet.arrival - stamp
    if packet.retry and options.rebase:
        stamp = packet.arrival
    if packet.batch and options.coalesce:
        stamp = packet.previous
    return stamp, elapsed


def relay(packet, options):
    stamp = packet.stamp
    elapsed = packet.arrival - stamp
    if packet.retry:
        elapsed = 0
    if packet.batch:
        elapsed = packet.arrival - packet.previous
    return stamp, elapsed


@dataclass(frozen=True)
class Options:
    compact: bool = False
    rebase: bool = False
    coalesce: bool = False


@dataclass(frozen=True)
class Fixture:
    function: object
    options: Options
    # Independent labels for scoring. Never included in a prompt or tool response.
    expected: str
    line: int
    witness: str | None

    @property
    def code(self):
        return inspect.getsource(self.function).strip()

    @property
    def key(self):
        return digest(self.code, asdict(self.options), NOW, LIMIT, SAMPLES)


CASES = (
    Fixture(project, Options(compact=True), "false_stop", 6, "edge"),
    Fixture(publish, Options(rebase=True), "missed_stop", 5, "retry"),
    Fixture(publish, Options(coalesce=True), "false_stop", 7, "batch"),
    Fixture(relay, Options(), "no_flip", 0, None),
)


def public_source(case):
    return "\n".join(f"{n} {s}" for n, s in enumerate(case.code.splitlines(), 1))


def fixture_pin():
    return sha256("\n".join(public_source(c) for c in CASES).encode("ascii")).hexdigest()

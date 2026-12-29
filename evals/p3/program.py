"""Small, non-executable wire language for ordering stimuli and asserting ROS messages."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CHANNELS = ("grid", "raw", "grid_update", "raw_update")
CHECKS = {
    prefix + c: (c, prefix == "expect_") for c in CHANNELS for prefix in ("expect_", "absent_")
}
OPS = ("join", "publish", "edit", "resize", *CHECKS)
MAX_OPS = 16
MAX_READS = 3
STEPS = MAX_READS + 1
RESERVE = 8192 * 2 + 512 * 8


def pinned(name, expected):
    data = (ROOT / name).read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError("Changed experiment input")
    return data.decode().strip()


TICKET = pinned(
    "tickets/k7.txt", "66b404482e1e783f8943d527f83e112bae4e5dd364e424d2c3648d669dd0a469"
)
_EXCERPTS = pinned(
    "publisher.txt", "4cefeb2c1f5740f7729082fdc90fc81a93f6e21c03bcf900a84b3fccda4fc6f5"
)
READS = {
    name: " ".join(line.strip() for line in body.splitlines() if not line.strip().startswith("//"))
    for name, body in (s.split("\n", 1) for s in _EXCERPTS.split("\n@@ ")[1:])
}


@dataclass(frozen=True)
class Check:
    phase: str
    channel: str
    present: bool


@dataclass(frozen=True)
class Experiment:
    mode: str
    checks: tuple[Check, ...]


def compile_plan(programs):
    if not isinstance(programs, list) or not 1 <= len(programs) <= 2:
        raise ValueError("Expected one or two runs")
    experiments = []
    for ops in programs:
        if (
            not isinstance(ops, list)
            or not 3 <= len(ops) <= MAX_OPS
            or any(type(op) is not str or op not in OPS for op in ops)
        ):
            raise ValueError("Unknown instruction or exceeded budget")
        if ops[:2] not in (["join", "publish"], ["publish", "join"]):
            raise ValueError("Missing setup")
        phase = "initial"
        checks = []
        for op in ops[2:]:
            if op == "edit" and phase == "initial":
                phase = "delta"
            elif op == "resize" and phase == "delta":
                phase = "resize"
            elif op in CHECKS:
                channel, present = CHECKS[op]
                if any(c.phase == phase and c.channel == channel for c in checks):
                    raise ValueError("Repeated or conflicting check")
                checks.append(Check(phase, channel, present))
            else:
                raise ValueError("Unrecorded event order")
        if not checks:
            raise ValueError("Missing assertion")
        experiments.append(Experiment("early" if ops[0] == "join" else "late", tuple(checks)))
    return tuple(experiments)

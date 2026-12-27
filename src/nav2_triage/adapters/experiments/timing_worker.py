"""Trusted fixed kernel launched with isolated CPython. No project imports or plugins."""

import hashlib
import json
import os
import sys
from typing import TypedDict


class Payload(TypedDict):
    scans: list[tuple[str, str]]
    window: dict[str, str]
    tick_ms: int
    timeout_ns: str


def compute(payload: Payload) -> dict[str, str | int | None]:
    scans = payload["scans"]
    start = int(payload["window"]["start_ns"])
    end = int(payload["window"]["end_ns"])
    timeout = int(payload["timeout_ns"])
    step = payload["tick_ms"] * 1_000_000
    ticks = range(start, end, step)
    if not 1 <= len(ticks) <= 30_000 or not 1 <= len(scans) <= 4096:
        raise ValueError
    cursor = 0
    stale = 0
    gaps = 0
    first = None
    peak = 0
    for tick in ticks:
        # Template policy: arrivals at this tick precede evaluation. Equality is fresh.
        while cursor + 1 < len(scans) and int(scans[cursor + 1][0]) <= tick:
            cursor += 1
        age = tick - int(scans[cursor][1])
        peak = max(peak, age)
        if age > timeout:
            stale += 1
            if tick - int(scans[cursor][0]) > timeout:
                gaps += 1
            if first is None:
                first = str(tick)
    return {
        "scope": "timing_model_only",
        "ticks": len(ticks),
        "stale_ticks": stale,
        "arrival_gap_ticks": gaps,
        "recent_arrival_stale_ticks": stale - gaps,
        "first_stale_ns": first,
        "max_age_ns": str(peak),
    }


def _restrict(event: str, args: tuple[object, ...]) -> None:
    if event == "open" or event.startswith(("socket.", "subprocess.", "os.", "ctypes.")):
        raise PermissionError


def _guard() -> None:
    if len(sys.argv) != 3:
        raise SystemExit(71)
    if sys.platform == "linux":
        import ctypes
        import resource
        import signal

        libc = ctypes.CDLL(None)
        # Arm parent death first, then detect a parent lost during startup.
        if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0 or os.getppid() != int(sys.argv[1]):
            raise SystemExit(71)
        for kind, limit in (
            (resource.RLIMIT_AS, 128 * 1024 * 1024),
            (resource.RLIMIT_CPU, 2),
            (resource.RLIMIT_FSIZE, 0),
            (resource.RLIMIT_CORE, 0),
        ):
            _, hard = resource.getrlimit(kind)
            cap = limit if hard == resource.RLIM_INFINITY else min(hard, limit)
            resource.setrlimit(kind, (cap, cap))
    elif sys.platform != "win32":
        raise SystemExit(71)
    with open(__file__, "rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != sys.argv[2]:
            raise SystemExit(72)


if __name__ == "__main__":
    if not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode):
        raise SystemExit(2)
    try:
        _guard()
    except (OSError, ValueError):
        raise SystemExit(71) from None
    sys.addaudithook(_restrict)
    try:
        raw = sys.stdin.buffer.read(262145)
        if not raw or len(raw) > 262144:
            raise SystemExit(2)
        sys.stdout.write(json.dumps(compute(json.loads(raw))))
    except MemoryError:
        raise SystemExit(73) from None

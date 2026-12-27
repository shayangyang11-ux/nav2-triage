"""Fixed, synthetic timing challenges. Only ticks cross the inference boundary."""

from dataclasses import dataclass

from edge.sensing import ticks


@dataclass(frozen=True)
class Challenge:
    name: str
    period_ms: int
    length_ms: int
    kind: str | None = None
    start_ms: int = 0
    end_ms: int = 0
    shared: bool = False
    jitter: bool = False

    def stream(self):
        frames = []
        for i, at in enumerate(range(0, self.length_ms, self.period_ms)):
            affected = self.start_ms <= at < self.end_ms
            if affected and self.kind == "arrival_gap":
                continue
            stamp = self.start_ms - self.period_ms if affected else at
            arrival = at + ((0, 8, 17, 3, 32, 14)[i % 6] if self.jitter else 0)
            frames.append((arrival, stamp + 1))
        peers = [
            t
            for t in range(0, self.length_ms, 20)
            if not (self.shared and self.start_ms <= t < self.end_ms)
        ]
        return tuple(ticks(frames, peers, 0, self.length_ms, 100))


# Fixed before measurement. Every scenario starts a fresh detector history.
CASES = (
    Challenge("slow_normal", 500, 4000),
    Challenge("busy_normal", 50, 2500, jitter=True),
    Challenge("freeze", 100, 3000, "header_repeated", 1200, 2100),
    Challenge("scan_gap", 100, 3000, "arrival_gap", 1200, 1800),
    Challenge("shared_gap", 100, 3000, "arrival_gap", 1200, 1800, shared=True),
    Challenge("cold_gap", 100, 2000, "arrival_gap", 200, 1000),
    Challenge("short_gap", 50, 2500, "arrival_gap", 1000, 1350),
)

"""Fit the synthetic reference classifier. No files from the evaluation set are read."""

import argparse
import json
import math
from hashlib import sha256
from pathlib import Path
from random import Random

from edge.linear import SCHEMA
from edge.sensing import FEATURES, Features, ticks


def training_set():
    rng = Random(7319)
    for period in (50, 80, 100, 125, 160, 200, 250):
        for mode in ("healthy", "jitter", "pause", "freeze", "blackout"):
            for _ in range(4):
                frames = []
                peers = []
                for i in range(26):
                    at = period * i + rng.randrange(0, period // 6)
                    if 12 <= i < 18 and mode == "blackout":
                        continue
                    if mode == "pause" and 12 <= i < 15:
                        continue
                    if mode == "jitter" and i == 12:
                        continue
                    stamp = period * (11 if mode == "freeze" and 12 <= i < 18 else i) + 1
                    frames.append((at, stamp))
                for t in range(0, 26 * period, 20):
                    if mode != "pause" or not 11 * period <= t < 15 * period:
                        peers.append(t)
                extractor = Features()
                for tick in ticks(frames, peers, 0, 26 * period, 100):
                    obs = extractor.step(tick)
                    if obs:
                        # Ground truth comes from the injection schedule, never from TimingWatch.
                        target = 12 * period <= tick.at_ms < 18 * period and (mode, obs.kind) in (
                            ("freeze", "header_repeated"),
                            ("blackout", "arrival_gap"),
                        )
                        yield (*obs.values, 1.0), int(target)


def fit(*, candidate=False):
    rows = list(training_set())
    weights = [0.0] * (len(FEATURES) + 1)
    for _ in range(180):
        grad = [0.0] * len(weights)
        for x, y in rows:
            z = sum(a * b for a, b in zip(weights, x, strict=True))
            error = 1 / (1 + math.exp(-z)) - y
            # Predeclared cost-sensitive variant. Penalize missing scan interruptions
            # twice as much, using only the synthetic injection schedule.
            if candidate and y and x[FEATURES.index("is_repeat")] == 0:
                error *= 2
            for i, value in enumerate(x):
                grad[i] += error * value
        for i, g in enumerate(grad):
            weights[i] -= 0.8 * (g / len(rows) + 0.001 * weights[i])
    params = [round(v, 8) for v in weights]
    model = {
        "schema": SCHEMA,
        "version": "0.2.0" if candidate else "0.1.0",
        "features": FEATURES,
        "weights": params[:-1],
        "bias": params[-1],
    }
    return (json.dumps(model, indent=2) + "\n").encode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--candidate", action="store_true")
    args = parser.parse_args()
    path = args.output
    data = fit(candidate=args.candidate)
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("xb") as f:
        f.write(data)
    print(sha256(data).hexdigest())

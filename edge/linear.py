"""Pinned, data-only logistic detector. No executable model formats or optional runtime."""

import json
import math
import re
from dataclasses import dataclass
from hashlib import sha256

from edge.sensing import FEATURES, Features, Tick

SCHEMA = "edge-logit/v1"
MAX_BYTES = 16384


def unique(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("Duplicate field")
    return values


@dataclass(frozen=True)
class Model:
    version: str
    digest: str
    weights: tuple[float, ...]
    bias: float

    @classmethod
    def load(cls, path, expected: str):
        with path.open("rb") as src:
            data = src.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES or sha256(data).hexdigest() != expected:
            raise ValueError("Untrusted model")
        obj = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
        if (
            type(obj) is not dict
            or set(obj) != {"schema", "version", "features", "weights", "bias"}
            or obj["schema"] != SCHEMA
            or obj["features"] != list(FEATURES)
            or not isinstance(obj["version"], str)
            or not re.fullmatch(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}", obj["version"])
            or not isinstance(obj["weights"], list)
            or len(obj["weights"]) != len(FEATURES)
            or any(
                type(x) not in (float, int) or not -100 <= x <= 100
                for x in [*obj["weights"], obj["bias"]]
            )
        ):
            raise ValueError("Invalid model contract")
        return cls(obj["version"], expected, tuple(obj["weights"]), obj["bias"])

    def probability(self, values: tuple[float, ...]) -> float:
        margin = self.bias + sum(w * x for w, x in zip(self.weights, values, strict=True))
        return 1 / (1 + math.exp(-max(-60.0, min(margin, 60.0))))


class LinearDetector:
    def __init__(self, model: Model):
        self.model = model
        self.features = Features()
        self.emitted: dict[str, int] = {}

    def step(self, tick: Tick) -> str | None:
        obs = self.features.step(tick)
        if obs is None or self.emitted.get(obs.kind) == obs.since_ms:
            return None
        p = self.model.probability(obs.values)
        if not 0 <= p <= 1:
            raise ValueError("Invalid probability")
        if p >= 0.5:
            if obs.kind == "arrival_gap":
                self.features.stamp = None
            self.emitted[obs.kind] = obs.since_ms
            return obs.kind
        return None

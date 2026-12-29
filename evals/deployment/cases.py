"""Project only verified P2-G measurements. No answer or arm ID in tool results."""

import json
from dataclasses import dataclass
from pathlib import Path

from nav2_triage.application.stop_inquiry import digest
from scripts.smoother_bench.evaluate import evaluate
from scripts.smoother_bench.protocol import ARMS, FILES, OPTION, REVISIONS
from scripts.smoother_bench.protocol import digest as file_hash

SNAPSHOT = Path(__file__).with_name("measurements.json")
PIN = "0b99c2203d796563393d8e301d62f0e9d9e6a4a746ef085bef529778bfd29196"
# Small public assignment excerpts from nav2_velocity_smoother/src/velocity_smoother.cpp.
# Upstream Samsung Research, Apache-2.0. Line ranges and revisions in docs/deployment-audit.md.
CODE = {
    "direct": "cmd_vel->header = command_->header;",
    "conditional": "if (stamp_smoothed_velocity_with_smoothing_time_) { cmd_vel->header.stamp = command_->header.stamp + delta_time_since_last_command; } else { cmd_vel->header.stamp = command_->header.stamp; }",
}
TOOLS = ("motion", "runtime", "source", "paired_test", "timing")
FINALS = ("legacy", "disabled", "enabled", "need_motion", "need_runtime", "conflict", "unresolved")


def extract(root: Path):
    review = evaluate(root, verify=True)
    if not review["passed"]:
        raise ValueError("P2-G controls failed")
    meta = json.loads((root / "capture.json").read_bytes())
    if file_hash(root / "capture.json") != review["capture_sha256"]:
        raise ValueError("Capture changed during review")
    arms = {}
    for name, (version, _) in ARMS.items():
        row = review["arms"][name]
        raw = meta["arms"][name]
        arms[name] = dict(
            recording=raw["recording"],
            binary=raw["binary"],
            revision=raw["revision"],
            policy=str(raw["parameters"].get(OPTION, "undeclared")).lower(),
            motion={k: row[k] for k in ("inputs", "outputs", "same_stamp", "changed")},
            timing={k: row[k] for k in ("input_jitter_ns", "max_gap_ns")},
            source_sha256=FILES[version]["src/velocity_smoother.cpp"],
        )
    return dict(capture_sha256=review["capture_sha256"], arms=arms)


@dataclass(frozen=True)
class Case:
    origin: str
    tools: dict[str, dict[str, str]]


def load(root=None):
    sample = extract(root) if root else json.loads(SNAPSHOT.read_bytes())
    if not root and digest(sample) != PIN:
        raise ValueError("Changed offline snapshot")
    arms = sample["arms"]
    paired = {
        key: str(arms[name]["motion"]["same_stamp"])
        for key, name in (("false_same_stamp", "default"), ("true_same_stamp", "enabled"))
    }

    def build(name, runtime=None, missing=None):
        arm = arms[name]
        settings = arms[runtime or name]
        old = arm["revision"] == REVISIONS["before"]
        tools = {
            "motion": {k: str(v) for k, v in arm["motion"].items()},
            "runtime": dict(stamp_option=settings["policy"]),
            "source": dict(excerpt="direct" if old else "conditional"),
            "paired_test": dict(status="no_matching_binary") if old else dict(paired),
            "timing": {k: str(v) for k, v in arm["timing"].items()},
        }
        if missing:
            tools[missing] = dict(status="unavailable")
            if missing == "motion":
                tools["timing"] = dict(status="unavailable")
        return Case(digest(sample["capture_sha256"], name, runtime, missing), tools)

    return sample, (
        build("default"),
        build("default", missing="runtime"),
        build("enabled"),
        build("default", runtime="enabled"),
        build("parent"),
        build("enabled", missing="motion"),
    )

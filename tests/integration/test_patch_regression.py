"""Host-only tests. Only a separate Jazzy run can supply actual motion evidence."""

import argparse
import json
import subprocess

import pytest
from pydantic import ValidationError

from nav2_triage.application.experiments.patch_regression import PatchTrial, build_schedule
from nav2_triage.application.experiments.repair import adapter_inputs
from nav2_triage.application.project_diff import Revision
from nav2_triage.application.source_index import index_snapshot
from nav2_triage.application.stamp_patch import transform
from scripts import run_jazzy, run_patch_regression
from scripts.jazzy_bench.bridge_profile import trusted_sources


def demo():
    return run_patch_regression.authorize(argparse.Namespace(demo=True))


def test_trusted_bridge_matches_exact_transform():
    sources = trusted_sources()
    source = sources["bridge_before.py"]
    index = index_snapshot(Revision("1" * 40, {"src/bridge.py": source}), "/demo/scan")
    assert transform(source, index.site)[0] == sources["bridge_after.py"]


def test_same_inputs_and_genuine_old_frame_control(monkeypatch, tmp_path):
    trial = demo()
    schedule = build_schedule(trial)
    inputs = adapter_inputs(schedule)
    for start in (0, 6):
        before, after, normal, blackout, delayed, obstacle = inputs[start : start + 6]
        assert before.stimulus == after.stimulus and before.adapter != after.adapter
        assert len(blackout.stimulus.timing.scans) == 1
        assert normal.stimulus.timing == obstacle.stimulus.timing and obstacle.stimulus.obstacle
        assert delayed.stimulus.timing == schedule.trials[start].timing
        for i, sample in enumerate(inputs[start : start + 6]):
            expected = schedule.trials[start + i]
            scans = sample.stimulus.timing.scans
            observed = tuple((t, scans[0][1] if i == 0 else h) for t, h in scans)
            assert observed == expected.timing.scans
            assert int(expected.timing.timeout_ns) == trial.timeout_ns
    calls = []
    monkeypatch.setattr(run_jazzy.subprocess, "run", lambda cmd, **opts: calls.append((cmd, opts)))
    run_jazzy.execute(schedule, tmp_path, bridge=True)
    ((cmd, opts),) = calls
    assert cmd[-1] == "--bridge" and not opts.get("shell")
    assert json.loads(opts["input"]) == [item.payload() for item in inputs]


@pytest.mark.parametrize(
    "change",
    [
        {"arrivals_ns": (-515000001, -115000000, -15000000)},
        {"arrivals_ns": (-515000000, -115000000, -115000000)},
        {"age_ns": 500000000},
        {"mode": "approved_patch"},
    ],
)
def test_invalid_profile_rejected(change):
    with pytest.raises(ValidationError):
        PatchTrial.model_validate(demo().model_dump() | change)


def test_incomplete_run_cannot_pass(monkeypatch, tmp_path):
    run = tmp_path / "new-run"
    verify = ["--demo", "--verify", str(run)]
    assert run_patch_regression.main(verify) == 2

    def fail(*args, **kwargs):
        raise subprocess.TimeoutExpired("bench", 1)

    monkeypatch.setattr(run_patch_regression, "execute", fail)
    assert run_patch_regression.main(["--demo", "--output", str(run)]) == 3
    assert run_patch_regression.main(verify) == 3
    assert not (run / "regression.json").exists()
    assert run_patch_regression.main(["--demo", "--output", str(run)]) == 2

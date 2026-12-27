"""EA-008 portable evidence, deadline and first-trigger window behavior."""

import json
import subprocess
import sys
from hashlib import sha256
from zipfile import ZipFile

import pytest

from edge.bench import MS
from edge.bench_cases import CASES
from edge.linear import Model
from evals.edge_bench import Trial, check
from evals.edge_window_check import policy, project
from scripts.bench_edge import MODELS, audit, package
from scripts.evaluate_edge import ROOT


@pytest.fixture(scope="module")
def kit(tmp_path_factory):
    folder = tmp_path_factory.mktemp("bench")
    app = folder / "bench.pyz"
    binary = package()
    assert binary == package()
    app.write_bytes(binary)
    with ZipFile(app) as z:
        assert "edge/service.py" not in z.namelist() and "edge/record.py" not in z.namelist()
    source = folder / "out.json"
    subprocess.run(
        [sys.executable, "-I", "-S", app, "--burst", "--output", source],
        check=True,
        cwd=folder,
        timeout=60,
    )
    return source


def test_round_trip_cold_start_and_no_promotion(kit, tmp_path):
    pin = sha256(kit.read_bytes()).hexdigest()
    output = tmp_path / "report"
    report = audit(
        kit, pin, output, "linux-arm64", window=ROOT / "examples/collector/window-gap.json"
    )
    assert report == audit(
        kit, pin, output, "linux-arm64", True, window=ROOT / "examples/collector/window-gap.json"
    )
    candidate = report["summary"]["candidate"]
    assert candidate["status"] == "blocked" and "unpaced" in candidate["issues"]
    assert candidate["logical_hits"] == 4
    assert report["summary"]["current"]["logical_hits"] == 3
    assert all(not r["rules"]["calibrated"]["miss"] for r in report["rows"])
    slow = report["rows"][0]
    assert len(slow["rules"]["fixed"]["false_alarms"]) == 8
    assert not slow["rules"]["calibrated"]["false_alarms"]
    assert slow["window"]["issues"] == ["healthy_trigger"]
    with pytest.raises(ValueError, match="receipt"):
        audit(kit, "0" * 64, output, "linux-arm64", True)


def test_missing_and_mismatched_measurements(kit, tmp_path):
    data = json.loads(kit.read_bytes())
    data["runs"]["candidate"].pop()
    fake = tmp_path / "fake.json"
    fake.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="trial set"):
        audit(fake, sha256(fake.read_bytes()).hexdigest(), tmp_path / "report", "linux-arm64")


def test_logical_hit_can_arrive_too_late(kit):
    i = next(i for i, c in enumerate(CASES) if c.name == "scan_gap")
    case = CASES[i]
    row = json.loads(kit.read_bytes())["runs"]["candidate"][i]
    row.update(elapsed_ns=case.length_ms * MS, p95_lag_ns=0)
    row["alerts"][0]["reply_ns"] = case.end_ms * MS
    model = Model.load(*MODELS["candidate"])
    row["stats"]["child_peak_bytes"] = 90 * 1024**2
    result = check(case, Trial.model_validate(row), model, True)
    assert result["score"]["delay_ms"] == 300
    assert {"late_reply", "child_peak_bytes"} <= set(result["issues"])
    row["alerts"].clear()
    assert check(case, Trial.model_validate(row), model, True)["issues"] == ["divergence"]
    row["stats"]["completed"] -= 1
    with pytest.raises(ValueError, match="accounting"):
        check(case, Trial.model_validate(row), model, True)


def test_pre_and_post_window_boundaries():
    case = next(c for c in CASES if c.name == "freeze")
    config = policy(ROOT / "examples/collector/window-gap.json")
    assert project(case, config)["issues"] == ["missed_recovery"]
    at_end = config.model_copy(update={"post_ms": 600})
    assert project(case, at_end)["issues"] == ["missed_recovery"]
    wider = policy(ROOT / "examples/collector/window-corridor.json")
    assert project(case, wider)["issues"] == []

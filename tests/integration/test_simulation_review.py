"""Use real synthetic CDR bytes, including intentional protection and data failures."""

import json
import shutil
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.experiments.simulation import CaptureIndex, plan
from nav2_triage.application.experiments.simulation_review import review
from nav2_triage.application.experiments.suite import TimingSuite
from nav2_triage.application.inspect import load_document
from nav2_triage.application.ports import InputError
from nav2_triage.bootstrap import main
from nav2_triage.domain.collector import fingerprint
from scripts.make_simulation_examples import clip

ROOT = Path(__file__).resolve().parents[2] / "examples/regression"
SUITE = load_document(ROOT / "scans.json", TimingSuite)
PLAN = plan(SUITE)
INDEX = load_document(ROOT / "simulation/captures.json", CaptureIndex)


def test_recording_observations():
    assert INDEX.plan_sha256 == fingerprint(PLAN)
    result = review(PLAN, INDEX, ROOT / "simulation", McapReader())
    assert (
        result.status == "passed"
        and result.scope == "recording_only"
        and result.origin == "synthetic"
    )
    assert len(result.observations) == 8
    for row in result.observations:
        assert len(row.probes) == 2
        for p in row.probes:
            assert (p.output.linear_x_m_s == 0) == (row.arm in ("original", "blackout"))
    assert result.observations[0].probes[0].age_ns == "970000000"


@pytest.mark.parametrize(
    ("n", "stop", "omit", "status", "reason"),
    [
        (0, False, False, "not_reproduced", "stop_not_observed"),
        (1, True, False, "regression", "forward_failed"),
        (2, False, True, "not_reproduced", "incomplete_probe"),
        (3, False, False, "regression", "blackout_unprotected"),
    ],
)
def test_observed_response_changes_verdict(tmp_path, n, stop, omit, status, reason):
    root = shutil.copytree(ROOT / "simulation", tmp_path / "clips")
    captures = list(INDEX.captures)
    captures[n] = clip(
        root / "altered.mcap", PLAN.trials[n], 11000000000, stop=stop, omit_last=omit
    )
    report = review(
        PLAN, INDEX.model_copy(update={"captures": tuple(captures)}), root, McapReader()
    )
    assert report.status == status and report.observations[n].reason == reason


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("timeout_ns", "1", "trial_mismatch"),
        ("recording_sha256", "a" * 64, "recording_mismatch"),
        ("shift_ns", "999999999", "timeline_mismatch"),
        ("arm", "blackout", "plan_mismatch"),
    ],
)
def test_wrong_clip_is_not_a_product_result(field, value, code):
    first = INDEX.captures[0].model_copy(update={field: value})
    altered = INDEX.model_copy(update={"captures": (first, *INDEX.captures[1:])})
    with pytest.raises(InputError) as caught:
        review(PLAN, altered, ROOT / "simulation", McapReader())
    assert caught.value.code == code


def test_command_change_invalidates_comparison(tmp_path):
    root = shutil.copytree(ROOT / "simulation", tmp_path / "clips")
    captures = list(INDEX.captures)
    captures[1] = clip(root / "altered.mcap", PLAN.trials[1], 1000000000, stop=False, speed=0.12)
    with pytest.raises(InputError, match="same command"):
        review(PLAN, INDEX.model_copy(update={"captures": tuple(captures)}), root, McapReader())


def test_capture_paths_and_duplicates():
    for field, value in (
        ("recording", "../unrelated.mcap"),
        ("recording_sha256", INDEX.captures[2].recording_sha256),
    ):
        data = INDEX.model_dump(mode="json")
        data["captures"][0][field] = value
        with pytest.raises(ValidationError):
            CaptureIndex.model_validate_json(json.dumps(data))


def test_cli_export_does_not_overwrite(tmp_path, monkeypatch, capsys):
    output = tmp_path / "review"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "nav2-triage",
            "experiment",
            "simulation-review",
            str(ROOT / "scans.json"),
            str(ROOT / "simulation/captures.json"),
            "--output",
            str(output),
            "--json",
        ],
    )
    assert main() == 0
    assert json.loads(capsys.readouterr().out) == json.loads((output / "review.json").read_bytes())
    assert "合成演练" in (output / "index.html").read_text("utf-8")
    assert main() == 2
    assert json.loads(capsys.readouterr().out)["code"] == "output_exists"

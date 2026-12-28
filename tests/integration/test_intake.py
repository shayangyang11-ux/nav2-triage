"""Unbundled recordings must remain reviewable without inferring a deployment."""

import json
import shutil
from pathlib import Path
from unittest.mock import patch

import pytest
from jsonschema import Draft202012Validator

from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.compatibility import check_compatibility
from nav2_triage.application.inspect import inspect_incident, load_manifest
from nav2_triage.application.intake import intake
from nav2_triage.application.investigate import Investigator
from nav2_triage.application.ports import InputError
from nav2_triage.application.preflight import preflight
from nav2_triage.interfaces.cli import execute

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples"
SOURCE = EXAMPLES / "incidents/stale.mcap"
TARGET = EXAMPLES / "collector/target.json"
READER = McapReader()


def test_no_target_does_not_guess_motion_roles_or_clock(capsys):
    assert execute(["intake", str(EXAMPLES / "stop/stop.mcap"), "--json"], READER) == 0
    result = json.loads(capsys.readouterr().out)
    schema = json.loads((ROOT / "contracts/v1/intake-review.schema.json").read_bytes())
    Draft202012Validator(schema).validate(result)
    assert result["status"] == "inventory"
    assert result["review_sha256"] is None and not result["saved"]
    assert [g["role"] for g in result["gaps"]] == ["odometry"]
    for signal in result["signals"]:
        assert signal["declared"] is None
        assert {"upstream", "output"} <= set(signal["candidates"])


def test_one_pass_preview_to_investigation_and_content_pin(tmp_path, capsys):
    source = tmp_path / "robot.mcap"
    shutil.copyfile(SOURCE, source)
    dest = tmp_path / "job.json"
    args = ["intake", str(source), "--target", str(TARGET), "--clock", "simulation", "--json"]
    with patch.object(READER, "read_window", wraps=READER.read_window) as read:
        assert execute(args, READER) == 0
        read.assert_called_once()
    preview = json.loads(capsys.readouterr().out)
    assert not dest.exists() and preview["status"] == "review"
    assert preview["window"]["end_ns"] == str(int(preview["file_stats"]["last_ns"]) + 1)
    save = [*args, "--save", str(dest), "--confirm", preview["review_sha256"]]
    assert execute(save, READER) == 0
    assert json.loads(capsys.readouterr().out) == dict(preview, saved=True)
    manifest = load_manifest(dest)
    assert manifest.expected_recording_sha256 == preview["recording_sha256"]
    assert manifest.recording == source.name
    assert not manifest.role_clocks and manifest.deployment.source_timeout_ns is None
    assert check_compatibility(dest, READER).model_dump(mode="json") == preview["compatibility"]
    run = Investigator(READER, ScriptedModel()).investigate(dest)
    assert run.input_sha256 == preview["review_sha256"] and run.trace.status == "completed"
    assert execute(save, READER) == 2
    assert json.loads(capsys.readouterr().out)["code"] == "output_exists"
    shutil.copyfile(EXAMPLES / "incidents/protection.mcap", source)
    for operation in (inspect_incident, preflight):
        with pytest.raises(InputError) as error:
            operation(dest, READER)
        assert error.value.code == "recording_mismatch"


def test_changed_settings_cannot_reuse_approval(tmp_path):
    path = tmp_path / "robot.mcap"
    shutil.copyfile(SOURCE, path)
    approval = intake(path, READER, target_path=TARGET, clock="simulation").review_sha256
    dest = tmp_path / "job.json"
    for clock, end, name in (
        ("system", None, None),
        ("simulation", "2350000000", None),
        ("simulation", None, "other"),
    ):
        with pytest.raises(InputError) as error:
            intake(
                path,
                READER,
                target_path=TARGET,
                clock=clock,
                incident_id=name,
                start_ns="1000000000" if end else None,
                end_ns=end,
                output=dest,
                confirm=approval,
            )
        assert error.value.code == "stale_review"
        assert not dest.exists()


def test_missing_signals_and_unknown_clock_block_export():
    review = intake(SOURCE, READER, target_path=TARGET)
    assert "unknown_domain" in review.blockers and review.review_sha256 is None
    mismatch = intake(SOURCE, READER, target_path=EXAMPLES / "inventory/omni.json", clock="system")
    assert mismatch.status == "blocked"
    assert {g.topic for g in mismatch.gaps} == {
        "/cart/intent",
        "/cart/drive",
        "/cart/wheel_feedback",
    }
    assert mismatch.review_sha256 is None
    empty = intake(
        EXAMPLES / "stop/stop.mcap",
        READER,
        target_path=TARGET,
        clock="simulation",
        start_ns="1300000000",
        end_ns="1500000000",
    )
    assert "empty_window:upstream" in empty.blockers


@pytest.mark.parametrize("name", ["ackermann", "mecanum", "vendor"])
def test_declared_motion_adapters_apply_without_vehicle_specific_branches(tmp_path, name):
    example = json.loads((EXAMPLES / "motion" / f"{name}.json").read_bytes())
    data = json.loads(TARGET.read_bytes())
    data["motion"] = example["deployment"]["motion"]
    data["topics"] = example["topics"]
    target = tmp_path / "target.json"
    target.write_text(json.dumps(data), encoding="utf-8")
    path = EXAMPLES / "motion" / example["recording"]
    review = intake(path, READER, target_path=target, clock="simulation")
    assert not review.blockers and review.review_sha256
    assert review.compatibility.kinematics == data["motion"]["kinematics"]
    assert not review.gaps


def test_reject_wrong_context_type_instead_of_using_topic_suffix(tmp_path):
    data = json.loads(TARGET.read_bytes())
    data["topics"]["navigation"], data["topics"]["observation"] = (
        data["topics"]["observation"],
        data["topics"]["navigation"],
    )
    target = tmp_path / "wrong.json"
    target.write_text(json.dumps(data), encoding="utf-8")
    review = intake(SOURCE, READER, target_path=target, clock="simulation")
    assert {"wrong_type:observation", "wrong_type:navigation"} <= set(review.blockers)
    assert review.review_sha256 is None


@pytest.mark.parametrize(
    "params,code",
    [
        ({"start_ns": "1"}, "invalid_window"),
        ({"start_ns": "2", "end_ns": "2"}, "invalid_intake"),
        ({"output": Path("unknown.json")}, "confirmation_required"),
        ({"output": Path("unknown.json"), "confirm": "0" * 64}, "intake_blocked"),
    ],
)
def test_invalid_request(params, code):
    with pytest.raises(InputError) as error:
        intake(SOURCE, READER, **params)
    assert error.value.code == code

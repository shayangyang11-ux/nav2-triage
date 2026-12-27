"""Pinned deployment, counterfactual snapshots and fail-closed parameter parsing."""

import json
import shutil
from pathlib import Path

import pytest
from pydantic import ValidationError

from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.diagnose import check_parameters
from nav2_triage.application.investigate import Investigator
from nav2_triage.application.ports import InputError
from nav2_triage.application.preflight import locate, preflight
from nav2_triage.application.report import Report, build_report
from nav2_triage.interfaces.cli import execute

ROOT = Path(__file__).resolve().parents[2] / "examples/configuration"
READER = McapReader()
SERVICE = Investigator(READER, ScriptedModel())


@pytest.fixture
def case(tmp_path):
    for name in ("single.json", "monitor.yaml", "stale.mcap"):
        shutil.copyfile(ROOT / name, tmp_path / name)
    return tmp_path / "single.json"


def replace(case, old, new):
    path = case.with_name("monitor.yaml")
    text = path.read_text("utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


def test_same_recording_rebinds_identity_and_revokes_old_evidence(case):
    report = build_report(case, SERVICE)
    snap = report.snapshot
    assert report.diagnosis.configuration.timeout_ns == "500000000"
    assert snap.parameters.settings.sources[0].timeout_origin == "source"
    assert snap.parameters.settings.sources[1].timeout_origin == "node"
    replace(case, "source_timeout: 0.5", "source_timeout: 0.8")
    after = preflight(case, READER, run_id=snap.run_id)
    assert (
        snap.input_sha256 != after.input_sha256 and snap.recording_sha256 == after.recording_sha256
    )
    with pytest.raises(InputError, match="No matching observation"):
        locate(case, READER, snap.run_id, snap.evidence[0].evidence_id)
    with pytest.raises(InputError, match="no longer matches"):
        build_report(case, SERVICE, archived=report.investigation)
    assert build_report(case, SERVICE).diagnosis.observation.state == "fresh"


@pytest.mark.parametrize(
    ("old", "new", "issue"),
    [
        ("source_timeout: 0.5", "source_timeout: 0.0", "no_timeout_source"),
        ("type: scan", "type: scan\n      enabled: false", "source_disabled"),
        ("topic: scan", "topic: wrong", "source_unmapped"),
        ("base_frame_id: base_link", "base_frame_id: chassis", "frame_mismatch"),
        ("cmd_vel_in_topic: cmd_vel_smoothed", "cmd_vel_in_topic: other", "topic_mismatch"),
        ("state_topic: collision_monitor_state", "state_topic: other", "topic_mismatch"),
        ("collision_monitor:", "other:", "node_missing"),
        ("action_type: stop", "unrelated: stop", "parameter_missing"),
    ],
)
def test_blockers(case, old, new, issue):
    replace(case, old, new)
    report = build_report(case, SERVICE)
    assert report.diagnosis.configuration.issues[0].code == issue
    assert report.investigation.decision.verdict == "inconclusive"
    assert report.investigation.trace.accepted.need == "review_conflict"
    assert not report.hypotheses


def test_source_and_node_default(case):
    replace(case, "source_timeout: 0.5", "")
    assert check_parameters(case, READER).review.timeout_ns == "1000000000"
    replace(case, "source_timeout: 1.0", "")
    check = check_parameters(case, READER)
    assert check.review.timeout_ns == "2000000000"
    assert check.parameters.settings.sources[0].timeout_origin == "jazzy_default"


def test_operator_assertions_cannot_override_snapshot(case):
    data = json.loads(case.read_bytes())
    data["deployment"].update(source_timeout_ns="12", stop_polygons=["Wrong"])
    case.write_text(json.dumps(data), encoding="utf-8")
    audit = check_parameters(case, READER)
    assert {i.code for i in audit.review.issues} == {"timeout_mismatch", "zones_mismatch"}
    assert audit.decision.reason == "configuration_conflict"


@pytest.mark.parametrize(
    "fragment",
    [
        "front.source_timeout: 0.8",
        "source_timeout: 0.8",
        "loop: &loop [*loop]",
        "x: !!str secret",
        "x: " + "[" * 20 + "]" * 20,
        "other: 1\n---\nnew: 2",
    ],
)
def test_reject_ambiguous_snapshots(case, fragment):
    with case.with_name("monitor.yaml").open("a", encoding="utf-8") as stream:
        stream.write("\n    " + fragment + "\n")
    with pytest.raises(InputError) as error:
        preflight(case, READER)
    assert error.value.code == "invalid_parameters" and "secret" not in str(error.value)


def test_unrelated_parameters_are_not_retained(case):
    replace(case, "source_timeout: 1.0", "source_timeout: 1.0\n    operator_note: internal_note")
    report = build_report(case, SERVICE)
    assert "internal_note" not in report.model_dump_json()
    raw = report.model_dump(mode="json")
    raw["diagnosis"]["configuration"]["status"] = "limited"
    with pytest.raises(ValidationError):
        Report.model_validate_json(json.dumps(raw))
    raw = report.model_dump(mode="json")
    raw["snapshot"]["parameters"]["sha256"] = "a" * 64
    with pytest.raises(ValidationError, match="fingerprint mismatch"):
        Report.model_validate_json(json.dumps(raw))


def test_cli_explains_conflict(capsys):
    assert execute(["configuration", str(ROOT / "conflict.json"), "--json"], READER) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["review"]["issues"][0]["code"] == "zone_disabled"
    assert execute(["configuration", str(ROOT / "protection.json")], READER) == 0
    assert "500000000 (source)" in capsys.readouterr().out

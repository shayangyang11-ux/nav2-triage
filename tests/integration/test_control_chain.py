"""The same absence means different things in two declared deployments."""

import json
from pathlib import Path

import pytest

from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.diagnose import diagnose_incident
from nav2_triage.application.extensions import RecordingSources
from nav2_triage.application.inspect import inspect_incident, load_manifest
from nav2_triage.application.investigate import Investigator
from nav2_triage.application.ports import InputError
from nav2_triage.application.report import Report, build_report
from nav2_triage.diagnostics.velocity_chain import localize
from nav2_triage.domain.control_chain import CHAINS, EDGES
from nav2_triage.domain.incident import Deployment
from nav2_triage.domain.verdict import Motion, Rules

CASES = Path(__file__).resolve().parents[2] / "examples" / "chains"
READER = RecordingSources({"ros2_mcap": McapReader()})


def test_direct_vs_missing():
    service = Investigator(READER, ScriptedModel())
    direct = build_report(CASES / "direct.json", service)
    missing = build_report(CASES / "missing.json", service)
    assert direct.snapshot.recording_sha256 == missing.snapshot.recording_sha256
    assert direct.snapshot.input_sha256 != missing.snapshot.input_sha256
    assert direct.investigation.decision.boundary == "upstream_to_output"
    assert direct.investigation.decision.verdict == "expected_stop"
    assert missing.investigation.decision.next_steps == ("capture_continuous:smoothed",)
    assert missing.investigation.decision.boundary is None
    assert missing.investigation.trace.reason == "collect"
    assert not inspect_incident(CASES / "direct.json", READER).missing_roles
    assert inspect_incident(CASES / "missing.json", READER).missing_roles == ["smoothed"]


def test_arbiter_and_round_trip():
    path = CASES / "arbiter.json"
    report = build_report(path, Investigator(READER, ScriptedModel()))
    assert Report.model_validate_json(report.model_dump_json()) == report
    decision = diagnose_incident(path, READER).decision
    assert decision == report.investigation.decision
    assert decision.boundary == "smoothed_to_arbiter"
    assert decision.limitations == ("no_causal_attribution",)


def test_supported_paths_and_transitions():
    for roles in CHAINS:
        config = Deployment.model_validate_json(
            json.dumps({"config_id": "test", "control_chain": roles})
        )
        for i in range(1, len(roles)):
            chain = tuple(
                Motion(role=r, state="moving" if j < i else "stopped")
                for j, r in enumerate(config.control_chain)
            )
            assert localize(chain, Rules()) == EDGES[roles[i - 1], roles[i]]


def test_reject_contradictory_mapping_or_unknown_reader(tmp_path):
    raw = json.loads((CASES / "direct.json").read_bytes())
    path = tmp_path / "bad.json"
    raw["topics"]["smoothed"] = "/undeclared"
    path.write_text(json.dumps(raw))
    with pytest.raises(InputError, match="outside deployment"):
        load_manifest(path)
    del raw["topics"]["smoothed"]
    raw["deployment"]["control_chain"] = ["upstream", "output", "output", "odometry"]
    path.write_text(json.dumps(raw))
    with pytest.raises(InputError, match="Expected upstream"):
        load_manifest(path)
    manifest = load_manifest(CASES / "direct.json").model_copy(
        update={"recording_adapter": "unknown"}
    )
    with pytest.raises(InputError, match="No installed reader"):
        READER.read_window(CASES / "direct.mcap", manifest)

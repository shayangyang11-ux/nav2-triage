"""Golden cases traverse the real CDR decoder, preflight and rule baseline."""

import json
import shutil
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.diagnose import diagnose_incident
from nav2_triage.application.ports import InputError
from nav2_triage.application.preflight import locate, preflight
from nav2_triage.domain.verdict import Diagnosis

ROOT = Path(__file__).resolve().parents[2]
FOLDER = ROOT / "examples" / "incidents"
READER = McapReader()


@pytest.mark.parametrize(
    ("case", "verdict", "scan", "age"),
    [
        ("protection", "expected_stop", "fresh", "35000000"),
        ("stale", "mechanism_supported", "stale", "585000000"),
        ("uncertain", "inconclusive", "blocked", None),
    ],
)
def test_d01_golden_and_references(case, verdict, scan, age):
    path = FOLDER / f"{case}.json"
    expected = json.loads((FOLDER / f"{case}.diagnosis.json").read_text("utf-8"))
    schema = json.loads((ROOT / "contracts/v1/diagnosis.schema.json").read_text("utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(expected)
    result = diagnose_incident(path, READER, run_id=expected["run_id"])
    assert Diagnosis.model_validate_json(json.dumps(expected)) == result
    assert result.decision.verdict == verdict
    assert result.observation.state == scan and result.observation.scan_age_ns == age
    report = preflight(path, READER, run_id=result.run_id)
    index = {e.evidence_id: e for e in report.evidence}
    for check in (*result.velocity_chain, result.navigation, result.observation):
        assert check.evidence_ids
        assert set(check.evidence_ids) <= index.keys()
        for ref in check.evidence_ids:
            if check in result.velocity_chain:
                assert index[ref].role == check.role
        ref = check.evidence_ids[0]
        assert locate(path, READER, result.run_id, ref) == index[ref]
    if case == "uncertain":
        assert {"mixed_domains", "multiple_sources"} <= set(result.clock_blockers)
        assert all(m.onset_ns is None and m.sustained_ns is None for m in result.velocity_chain)
        assert result.decision.boundary is None
    else:
        assert result.navigation.state == "executing"
        assert result.decision.boundary == "smoothed_to_output"
        assert result.velocity_chain[2].onset_ns == "2000000000"
        assert result.velocity_chain[3].onset_ns == "2100000000"


def test_input_curves_are_identical():
    def curve(name):
        data = preflight(FOLDER / f"{name}.json", READER)
        return [
            (e.role, e.sample.log_ns, e.sample.velocity) for e in data.evidence if e.sample.velocity
        ]

    assert curve("protection") == curve("stale") == curve("uncertain")


def test_partial_demo_cannot_establish_physical_stop(case):
    result = diagnose_incident(case, READER)
    assert result.decision.verdict == "inconclusive"
    assert result.velocity_chain[0].state == "incomplete"
    assert result.velocity_chain[3].state == "missing"


@pytest.fixture
def change(tmp_path):
    def edit(name="stale", *, drop=(), deployment=None, **fields):
        body = json.loads((FOLDER / f"{name}.json").read_text("utf-8"))
        for role in drop:
            body["topics"].pop(role)
            body["role_clocks"].pop(role, None)
        if deployment is not None:
            body["deployment"] = deployment
        body.update(fields)
        shutil.copy(FOLDER / body["recording"], tmp_path)
        path = tmp_path / "manifest.json"
        path.write_text(json.dumps(body), encoding="utf-8")
        return path

    return edit


@pytest.mark.parametrize(
    ("fields", "why"),
    [
        ({"drop": ["observation"]}, "no_prior_scan"),
        ({"role_clocks": {}}, "unverified_scan_time"),
        ({"history_ns": "0"}, "insufficient_scan_history"),
        ({"deployment": {"config_id": "test"}}, "missing_timeout"),
        ({"deployment": {"config_id": "test", "source_timeout_ns": "0"}}, "timeout_disabled"),
        (
            {"deployment": {"config_id": "test", "source_timeout_ns": "535000000"}},
            "near_timeout_threshold",
        ),
    ],
)
def test_invalid_source_alone_never_proves_scan_timeout(change, fields, why):
    result = diagnose_incident(change(**fields), READER)
    assert result.observation.issue == why
    assert result.decision.verdict == "boundary_localized"
    assert result.decision.reason == "invalid_source_unresolved"


@pytest.mark.parametrize("role", ["odometry", "upstream", "smoothed", "output", "navigation"])
def test_missing_core_role_prevents_positive_diagnosis(change, role):
    result = diagnose_incident(change(drop=[role]), READER)
    assert result.decision.verdict == "inconclusive"
    assert result.decision.next_steps


def test_no_monitor_does_not_promote_stale_scan_to_cause(change):
    result = diagnose_incident(change(drop=["monitor"]), READER)
    assert result.observation.state == "stale"
    assert result.decision.verdict == "boundary_localized"


def test_unknown_polygon_is_not_assumed_configured(change):
    result = diagnose_incident(
        change("protection", deployment={"config_id": "other", "source_timeout_ns": "500000000"}),
        READER,
    )
    assert result.decision.reason == "unverified_polygon_stop"


def test_configuration_change_invalidates_references(change):
    first = diagnose_incident(change(), READER)
    path = change(deployment={"config_id": "new-version", "source_timeout_ns": "0"})
    with pytest.raises(InputError, match="No matching observation"):
        locate(path, READER, first.run_id, first.observation.evidence_ids[0])


@pytest.mark.parametrize(
    "value",
    [
        {"config_id": "test", "stop_polygons": ["invalid source"]},
        {"config_id": "test", "source_timeout_ns": 500},
        {"config_id": "test", "source_timeout_ns": str(2**64)},
        {"config_id": "test", "goal_id": "malformed"},
        {"source_timeout_ns": "10"},
    ],
)
def test_invalid_settings_do_not_reach_diagnostics(change, value):
    with pytest.raises(InputError) as error:
        diagnose_incident(change(deployment=value), READER)
    assert error.value.code == "invalid_manifest"

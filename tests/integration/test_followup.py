"""Offline counterfactuals for the first investigation policy."""

import json
import shutil
from pathlib import Path

import pytest
from pydantic import ValidationError

from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.investigate import Investigator
from nav2_triage.application.report import Report, build_report
from nav2_triage.application.verify import Review
from nav2_triage.harness.protocol import Rejection

CASES = Path(__file__).resolve().parents[2] / "examples/investigation"
SERVICE = Investigator(McapReader(), ScriptedModel())


@pytest.mark.parametrize(
    ("case", "tool", "signals", "verdict"),
    [
        ("tf", "inspect_tf_log", ("fresh", "not_checked", "tf_error_nearby"), "boundary_localized"),
        (
            "first-frame",
            "inspect_scan_history",
            ("missing", "first_after_event", "log_unavailable"),
            "boundary_localized",
        ),
        (
            "stale",
            "inspect_scan_history",
            ("stale", "repeated_stamp", "log_unavailable"),
            "mechanism_supported",
        ),
    ],
)
def test_policy(case, tool, signals, verdict):
    report = build_report(CASES / f"{case}.json", SERVICE)
    trace = report.investigation.trace
    assert trace.metrics.executions == 6 and trace.receipts[-1].tool == tool
    assert tuple(h.signal for h in report.hypotheses) == signals
    assert report.diagnosis.decision.verdict == verdict
    assert Review(report.snapshot)(trace.accepted, trace.receipts[:-1]) == Rejection(
        code="missing_followup"
    )
    assert Report.model_validate_json(report.model_dump_json()) == report


@pytest.mark.parametrize(
    ("key", "value", "signal"),
    [
        ("logger", "unrelated", "no_matching_log"),
        ("target_frame", "map", "no_matching_log"),
        ("source_frame", "other_laser", "not_checked"),
    ],
)
def test_same_recording_wrong_binding_has_no_tf_lead(tmp_path, key, value, signal):
    data = json.loads((CASES / "tf.json").read_bytes())
    data["deployment"]["investigation"][key] = value
    path = tmp_path / "case.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    shutil.copyfile(CASES / "tf.mcap", tmp_path / "tf.mcap")
    report = build_report(path, SERVICE)
    assert report.hypotheses[-1].signal == signal
    assert report.hypotheses[-1].status == "unresolved"
    if key == "source_frame":
        assert report.hypotheses[0].status == "unresolved"


def test_publication_requires_reproducible_support():
    report = build_report(CASES / "tf.json", SERVICE)
    assert "Transform lookup failed" not in report.model_dump_json()
    raw = report.model_dump(mode="json")
    raw["hypotheses"][-1]["status"] = "supported"
    with pytest.raises(ValidationError, match="Hypotheses differ"):
        Report.model_validate_json(json.dumps(raw))
    raw = report.model_dump(mode="json")
    row = next(e for e in raw["snapshot"]["evidence"] if e["role"] == "rosout")
    row["sample"]["tf_log_match"] = False
    with pytest.raises(ValidationError, match="Receipt differs"):
        Report.model_validate_json(json.dumps(raw))

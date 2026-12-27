"""MCAP -> parameter binding -> constrained agent -> independently replayable TF evidence."""

import json
import shutil
from pathlib import Path

import pytest
from pydantic import ValidationError

from evals.transforms import EXPECTED
from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.investigate import Investigator
from nav2_triage.application.report import Report, build_report
from nav2_triage.application.transform_check import check_transforms

ROOT = Path(__file__).resolve().parents[2] / "examples/transforms"
SERVICE = Investigator(McapReader(), ScriptedModel())


@pytest.mark.parametrize(("name", "status"), EXPECTED.items())
def test_review(name, status):
    path = ROOT / f"{name}.json"
    report = build_report(path, SERVICE)
    review = report.transform_review
    assert review.status == check_transforms(path, SERVICE.reader).review.status == status
    assert report.investigation.trace.receipts[-1].tool == "inspect_tf_chain"
    assert report.investigation.decision.reason == "invalid_source_unresolved"
    assert review.nearby_log_id in review.evidence_ids
    assert bool(review.pose) == (status == "available")
    assert Report.model_validate_json(report.model_dump_json()) == report
    if name == "covered":
        left, right = review.legs
        assert left.time_ns == "1960000000" and right.time_ns == "1985000000"
        assert [s.refs[0].index for s in left.steps[:2]] == [0, 1]
        assert right.steps[0].inverse
    if name == "future":
        assert review.legs[1].steps[0].latest_ns == "1990000000"
        assert all(
            e.evidence_id not in review.evidence_ids
            for e in report.snapshot.evidence
            if int(e.sample.log_ns) >= 2_000_000_000
        )
    if name == "latest":
        assert review.legs[0].time_ns == "1970000000"
        assert [s.status for s in review.legs[0].steps] == ["static", "exact", "interpolated"]


@pytest.mark.parametrize(
    ("change", "status"),
    [("clock", "unverified_clock"), ("history", "disconnected"), ("target", "invalid_query")],
)
def test_query_controls(tmp_path, change, status):
    data = json.loads((ROOT / "covered.json").read_bytes())
    query = data["deployment"]["transform_query"]
    if change == "clock":
        data["role_clocks"]["tf"]["header_on_log_clock"] = False
    if change == "history":
        query["include_static_history"] = False
    if change == "target":
        query["target_time_ns"] = "2000000000"
    for name in ("motion.mcap", "shift.yaml"):
        shutil.copyfile(ROOT / name, tmp_path / name)
    path = tmp_path / "test.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert build_report(path, SERVICE).transform_review.status == status


def test_attachment_tamper():
    report = build_report(ROOT / "covered.json", SERVICE)
    raw = report.model_dump(mode="json")
    raw["transform_review"]["pose"]["translation"][0] = 42.0
    with pytest.raises(ValidationError, match="Transform attachment"):
        Report.model_validate_json(json.dumps(raw))

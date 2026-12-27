"""Exercise the published data-only handoff against independently decoded ROS captures."""

import json
import shutil
from pathlib import Path
from xml.etree import ElementTree as XML

import pytest
from pydantic import ValidationError

from nav2_triage.application.experiments.patch_regression import PatchRegression
from nav2_triage.application.experiments.regression_case import (
    CaseResult,
    RegressionCase,
    draft_case,
    evaluate_case,
)
from nav2_triage.application.experiments.simulation import SimulationReview
from nav2_triage.application.inspect import load_document
from nav2_triage.application.ports import InputError
from nav2_triage.domain.collector import fingerprint
from nav2_triage.interfaces.case_report import junit
from scripts import regression_case, run_patch_regression

CASE = Path(__file__).resolve().parents[2] / "examples/regression/bridge"
ORIGIN = CASE / "origin"


def test_draft_can_move_without_execution_or_logs(tmp_path, monkeypatch):
    def disallow(*args, **kwargs):
        pytest.fail("An offline command attempted to start ROS")

    monkeypatch.setattr(run_patch_regression, "execute", disallow)
    source = shutil.copytree(ORIGIN, tmp_path / "source")
    (source / "captures/0.log").write_text("local only")
    draft = tmp_path / "draft"
    assert regression_case.main(["draft", str(source), "--demo", "--output", str(draft)]) == 0
    assert (draft / "case.json").read_bytes() == (CASE / "case.json").read_bytes()
    assert not (draft / "origin/captures/0.log").exists()
    moved = shutil.copytree(draft, tmp_path / "moved")
    out = tmp_path / "offline"
    assert regression_case.main(["verify", str(moved), "--demo", "--output", str(out)]) == 0
    result = load_document(out / "case-result.json", CaseResult)
    assert result.mode == "source_review" and result.source == result.observed
    assert len(XML.parse(out / "junit.xml").findall("testcase")) == 12
    assert regression_case.main(["verify", str(moved), "--demo", "--output", str(out)]) == 2


@pytest.mark.parametrize("field", ["speed", "order", "missing", "identity", "command"])
def test_assertions_are_owned_by_the_host(field):
    data = json.loads((CASE / "case.json").read_bytes())
    checks = data["spec"]["checks"]
    if field == "speed":
        checks[5]["speed_mm_s"] = 200
    elif field == "order":
        checks.reverse()
    elif field == "missing":
        checks.pop()
    elif field == "identity":
        data["case_id"] = "0" * 64
    else:
        data["spec"]["command"] = "untrusted"
    with pytest.raises(ValidationError):
        RegressionCase.model_validate_json(json.dumps(data))


@pytest.mark.parametrize(
    "file",
    [
        "case.json",
        "origin/captures/trial-3.mcap",
        "origin/captures/1.status.json",
        "origin/regression.json",
    ],
)
def test_reject_bad_evidence_before_launch(tmp_path, file, monkeypatch):
    package = shutil.copytree(CASE, tmp_path / "case")
    broken = package / file
    if file == "case.json":
        data = json.loads(broken.read_bytes())
        data["source"]["report_sha256"] = "1" * 64
        broken.write_text(json.dumps(data))
    elif file.endswith("mcap"):
        broken.rename(tmp_path / "missing.mcap")
    elif file.endswith("status.json"):
        broken.write_text('{"code":false,"elapsed_ms":1}')
    else:
        broken.write_bytes(b"{}")
    monkeypatch.setattr(run_patch_regression, "execute", lambda *a, **kw: pytest.fail("launched"))
    out = tmp_path / "bad"
    assert regression_case.main(["run", str(package), "--demo", "--output", str(out)]) == 2
    assert XML.parse(out / "junit.xml").find("testcase/error") is not None
    assert not (out / "run").exists()


@pytest.mark.parametrize(
    ("status", "tag"), [("not_reproduced", "skipped"), ("regression", "failure")]
)
def test_failed_runs_are_reportable_but_never_become_expectations(status, tag):
    case = load_document(CASE / "case.json", RegressionCase)
    result = load_document(ORIGIN / "regression.json", PatchRegression)
    report = load_document(ORIGIN / "review.json", SimulationReview)
    row = report.observations[0].model_copy(
        update={"status": status, "reason": "stop_not_observed"}
    )
    report = report.model_copy(
        update={"status": status, "observations": (row, *report.observations[1:])}
    )
    receipt = result.receipt.model_copy(
        update={"status": status, "review_sha256": fingerprint(report)}
    )
    result = result.model_copy(update={"receipt": receipt})
    with pytest.raises(InputError, match="reproduction"):
        draft_case(result, report)
    outcome = evaluate_case(case, result, report, "recording_review")
    assert outcome.status == status
    assert XML.fromstring(junit(outcome)).find(f"testcase/{tag}") is not None

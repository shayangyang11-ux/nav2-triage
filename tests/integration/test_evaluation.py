"""Exercise the real CDR path, publication gate and failure accounting."""

import json

import pytest
from pydantic import ValidationError

from evals.corpus import CASES, Scenario, generate
from evals.runner import _archives, evaluate
from evals.scoring import summarize
from evals.view import render
from nav2_triage.adapters.models.cloud import PROFILES, CloudModel
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.cloud import CloudGateway, approval_for
from nav2_triage.application.preflight import preflight
from nav2_triage.application.report import Report, cloud_report
from nav2_triage.diagnostics.baseline import diagnose
from nav2_triage.domain.verdict import Rules
from nav2_triage.harness.protocol import ProviderFailure


@pytest.fixture(scope="module")
def cases(tmp_path_factory):
    return generate(tmp_path_factory.mktemp("inputs") / "cases")


@pytest.mark.parametrize("shifted", [False, True])
def test_gate_and_links(tmp_path, shifted):
    root = tmp_path / "run"
    data = evaluate(root, shifted=shifted, followups=not shifted)
    assert data["passed"]
    assert json.loads((root / "results.json").read_bytes()) == data
    html = render(data)
    if not shifted:
        runtime = data["runtime"]
        assert runtime["equivalent"] == runtime["guided"]["total"] == 30
        assert runtime["fixed"]["total"] == 30 and runtime["cases"] == 10
        assert runtime["exhaustive_executions"] > runtime["guided"]["executions"]
        assert (root / "runtime/comparison.json").is_file()
        assert len(data["configuration"]) == 5
        for item in data["configuration"]:
            filename = f"configuration/{item['name']}.html"
            assert item["correct"] and filename in html and (root / filename).is_file()
        assert len(data["followups"]) == 3
        for item in data["followups"]:
            filename = f"followups/{item['name']}.html"
            assert item["correct"] and filename in html and (root / filename).is_file()
    for group in data["groups"].values():
        metrics = group["summary"]
        assert metrics["correct"] == metrics["total"] == 12
        assert metrics["boundary_hits"] == 6
        assert metrics["actionable_abstentions"] == metrics["expected"] == 3
        assert metrics["overclaims"] == metrics["false_alarms"] == 0
        with pytest.raises(ValueError):
            summarize(group["rows"][:-1] + group["rows"][:1])
    for row in data["groups"]["scripted"]["rows"]:
        stem = f"scripted/{row['case']}"
        assert (root / f"{stem}.html").is_file() and f"{stem}.html" in html
        report = Report.model_validate_json((root / f"{stem}.json").read_bytes())
        assert report.snapshot.input_sha256 == row["input_sha256"]
        if row["case"] in ("A01", "A02"):
            assert row["first_evidence_ms"] is not None
            assert report.investigation.trace.receipts[2].result.status == "partial"
            assert report.diagnosis.decision.limitations == ("recording_loss_not_excluded",)
    with pytest.raises(FileExistsError):
        evaluate(root)


@pytest.mark.parametrize("case", ["A01", "A02"])
def test_gap_is_versioned_and_needs_continuous_history(cases, case):
    snap = preflight(cases[case], McapReader())
    assert diagnose(snap, Rules(version="d01/1.0")).decision.reason == "incomplete_velocity_chain"
    current = diagnose(snap)
    assert current.decision.reason == "command_stream_gap"
    gap = next(m for m in current.velocity_chain if m.state == "incomplete")
    assert gap.onset_ns is None
    for ref in gap.evidence_ids:
        subset = tuple(e for e in snap.evidence if e.evidence_id != ref)
        changed = snap.model_copy(update={"evidence": subset})
        assert diagnose(changed).decision.reason == "incomplete_velocity_chain"
    assert diagnose(snap, Rules(max_response_ns="199999999")).decision.boundary is None
    assert diagnose(snap, Rules(max_gap_ns="200000000")).decision.boundary is None


@pytest.mark.parametrize("other", [{"monitor": "FrontStop"}, {"terminal": 5}])
def test_competing_stop_signal_blocks_gap(tmp_path, monkeypatch, other):
    monkeypatch.setitem(CASES, "A01", Scenario(silence="upstream", **other))
    case = generate(tmp_path / "cases")["A01"]
    result = diagnose(preflight(case, McapReader()))
    assert result.decision.reason == "conflicting_stop_signals"
    assert result.decision.boundary is None


def test_execution_failure_stays_in_denominator(tmp_path, monkeypatch):
    import evals.runner as runner

    original = runner.build_report

    def fail_one(path, *args):
        if path.parent.name == "A02":
            raise RuntimeError("sensitive input path")
        return original(path, *args)

    monkeypatch.setattr(runner, "build_report", fail_one)
    result = evaluate(tmp_path / "out")
    assert not result["passed"]
    summary = result["groups"]["scripted"]["summary"]
    assert summary["correct"] == 11 and summary["failures"] == 1 and summary["total"] == 12
    assert "sensitive input" not in json.dumps(result)
    assert "RuntimeError" in render(result)


def test_archived_failure_never_becomes_a_hit(cases, tmp_path):
    reader = McapReader()
    snap = preflight(cases["A03"], reader)
    profile = PROFILES["deepseek"]

    def offline(*args):
        raise ProviderFailure("provider_busy")

    gateway = CloudGateway(profile, lambda: CloudModel(profile, "fixture", offline))
    plan = gateway.preview(snap, 200000)
    old = plan.disclosure.model_copy(update={"rule_version": "d01/1.0"})
    assert "rule_version" not in old.model_dump_json()
    assert approval_for(old) != plan.approval
    result, audit = gateway.execute(snap, reader, 200000, plan.approval)
    report = cloud_report(snap, result, audit)
    source = tmp_path / "failed.json"
    source.write_text(report.model_dump_json(), encoding="utf-8")
    group = _archives(tmp_path, [source], cases)["archive-deepseek"]
    (row,) = group["rows"]
    assert row["fallback"] and not row["correct"] and row["verdict"] is None
    assert group["summary"]["failures"] == 1 and group["summary"]["passed"] is None
    assert group["summary"]["microcny_per_correct"] is None
    with pytest.raises(ValueError, match="distinct"):
        _archives(tmp_path, [source, source], cases)
    with pytest.raises(ValueError, match="outside"):
        _archives(tmp_path, [source], {"A04": cases["A04"]})
    changed = report.model_dump(mode="json")
    changed["investigation"]["rules"]["version"] = "d01/1.0"
    with pytest.raises(ValidationError):
        Report.model_validate_json(json.dumps(changed))

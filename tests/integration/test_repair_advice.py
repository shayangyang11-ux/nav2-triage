"""Replay the same measured frames with different deployment and source evidence."""

import json
from dataclasses import replace
from pathlib import Path

import pytest
from pydantic import ValidationError

from nav2_triage.adapters.recording.launch import StaticLaunch
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.launch_trace import prepare_launch
from nav2_triage.application.monitor_readback import review_readback
from nav2_triage.application.ports import InputError
from nav2_triage.application.preflight import locate
from nav2_triage.application.project_diff import Revision
from nav2_triage.application.repair_advice import RepairAdvice, advise
from nav2_triage.interfaces.cli import execute

ROOT = Path(__file__).resolve().parents[2] / "examples/configuration"
CASE = ROOT / "single.json"
XML = ROOT / "runtime/xml-readback.json"
PY = ROOT / "runtime/py-readback.json"


class Project:
    def snapshot(self, root, ref, paths):
        files = {
            "config/monitor.yaml": ROOT / "monitor.yaml",
            "config/site.yaml": ROOT / "launch/site.yaml",
            "config/multiple.yaml": ROOT / "multiple.yaml",
        }
        return Revision(
            json.loads(XML.read_bytes())["deployment_commit"],
            {p: files.get(p, ROOT / p).read_bytes() for p in paths},
        )


def context(name="single", ext="xml"):
    return prepare_launch(
        ROOT / f"{name}.json",
        ROOT,
        "overrides",
        f"launch/monitor.launch.{ext}",
        {"demo_bringup": "."},
        McapReader(),
        Project(),
        StaticLaunch(),
    )


def test_cli_reuses_one_read_and_locates_original_frames(tmp_path, capsys):
    class Counting(McapReader):
        calls = 0

        def read_window(self, recording, manifest):
            self.calls += 1
            return super().read_window(recording, manifest)

    reader = Counting()
    page = tmp_path / "advice.html"
    args = [
        "launch-trace",
        str(CASE),
        str(ROOT),
        "--launch",
        "launch/monitor.launch.xml",
        "--runtime",
        str(XML),
        "--advice",
        "--json",
        "--html",
        str(page),
    ]
    assert execute(args, reader, project=Project(), launch=StaticLaunch()) == 1
    assert reader.calls == 1
    advice = RepairAdvice.model_validate_json(capsys.readouterr().out)
    assert advice.scope == "review_only" and advice.status == "offline_candidate"
    assert advice.proposal.keep_timeout_ns == "500000000"
    assert advice.proposal.target_topic == "/demo/scan"
    assert "incident_readback" in advice.needs
    check = advice.event_check
    assert (check.same_stamp_count, check.arrival_gap_ns, check.age_ns, check.modeled_age_ns) == (
        6,
        "15000000",
        "585000000",
        "85000000",
    )
    run_id = advice.basis.trace.parameters.run_id
    for frame in check.frames:
        sample = locate(CASE, McapReader(), run_id, frame.evidence_id).sample
        assert (sample.log_ns, sample.header_ns, sample.ordinal) == (
            frame.arrival_ns,
            frame.header_ns,
            frame.ordinal,
        )
    html = page.read_text("utf8")
    assert "85 ms" in html and check.monitor_id in html and "config/monitor.yaml · L13" in html


def test_runtime_and_static_timeout_relaxation_both_stop_suggestions():
    ctx = context()
    for result in (advise(ctx, review_readback(ctx, PY)), advise(context(ext="py"))):
        assert result.status == "hold_protection" and result.proposal is None
        assert result.protection_fields == ("source.front.timeout_ns",)
        assert result.event_check.result == "repeat_explains_age"


def test_two_sources_need_independent_attribution_and_expected_stop_is_preserved():
    class Multi(Project):
        def snapshot(self, root, ref, paths):
            revision = super().snapshot(root, ref, paths)
            if "config/monitor.yaml" in paths:
                revision.files["config/monitor.yaml"] = (ROOT / "multiple.yaml").read_bytes()
            return revision

    ctx = prepare_launch(
        ROOT / "multiple.json",
        ROOT,
        "main",
        "launch/multiple.launch.xml",
        {},
        McapReader(),
        Multi(),
        StaticLaunch(),
    )
    multiple = advise(ctx)
    assert multiple.status == "request_evidence" and multiple.proposal is None
    assert multiple.event_check.result == "repeat_explains_age"
    assert "source_attribution" in multiple.needs
    expected = advise(context("protection"))
    assert expected.status == "no_change" and not expected.proposal and not expected.event_check


def test_different_run_cannot_be_spliced():
    ctx = context()
    with pytest.raises(InputError, match="same incident"):
        advise(ctx, review_readback(context(), XML))


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("modeled_age_ns", "1"),
        ("arrival_gap_ns", "0"),
        ("timeout_ns", "600000000"),
        ("monitor_id", "a" * 64),
    ],
)
def test_inconsistent_advice_contract_is_rejected(field, bad):
    report = advise(context()).model_dump(mode="json")
    report["event_check"][field] = bad
    with pytest.raises(ValidationError):
        RepairAdvice.model_validate_json(json.dumps(report))


def test_no_anchor_or_regressing_clock_blocks_candidate():
    ctx = context()
    for condition, need in (("missing", "scan_history"), ("regression", "clock_alignment")):
        rows = []
        for e in ctx.evidence.evidence:
            if e.role.value == "observation" and e.sample.ordinal < 5:
                if condition == "missing":
                    continue
                if e.sample.ordinal == 4:
                    e = e.model_copy(
                        update={"sample": e.sample.model_copy(update={"header_ns": "1250000000"})}
                    )
            rows.append(e)
        modified = replace(ctx, evidence=ctx.evidence.model_copy(update={"evidence": tuple(rows)}))
        result = advise(modified)
        assert result.status == "request_evidence" and need in result.needs and not result.proposal

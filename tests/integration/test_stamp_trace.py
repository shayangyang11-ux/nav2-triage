"""Recorded-order controls for P2-F. No middleware, provider, or vehicle required."""

import json

import pytest
from pydantic import ValidationError

from nav2_triage.adapters.models.disclosure import _project
from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.diagnose import stamp_trace
from nav2_triage.application.investigate import Investigator
from nav2_triage.application.report import Report, build_report
from nav2_triage.domain.control_chain import CHAINS, EDGES, Role
from nav2_triage.interfaces.cli import execute
from scripts.make_stamp_cases import scenario, write_case

READER = McapReader()
DIRECT = ("upstream", "output")
OUTPUT = [(1210, "output", 1190, 0.2), (1260, "output", 1190, 0.1)]
INPUT = [(1200, "upstream", 1190, 0.2), (1250, "upstream", 1240, 0.1)]


def test_identical_outputs_do_not_imply_identical_diagnoses(tmp_path):
    outputs = []
    for name, expected in (
        ("at-input", "input_repeat"),
        ("at-smoother", "downstream_repeat"),
        ("one-input", "single_input"),
    ):
        path = write_case(tmp_path / name, scenario(name))
        report = build_report(path, Investigator(READER, ScriptedModel()))
        outputs.append(
            [e.sample.payload_sha256 for e in report.snapshot.evidence if e.role == Role.OUTPUT]
        )
        assert report.investigation.decision.verdict == "inconclusive"
        result = report.stamp_trace.paths[0]
        assert result.outcome == expected
        assert result.signal == Role.OUTPUT
        assert result.divergence == ("upstream_to_smoothed" if name == "at-smoother" else None)
        assert [s.role.value for s in result.stages] == ["upstream", "smoothed", "output"]
        receipt = next(r for r in report.investigation.trace.receipts if r.tool == "inspect_clock")
        refs = {f.evidence_id for s in result.stages for f in (s.first, s.second) if f}
        assert refs.issubset(receipt.result.evidence_ids)
        projection = _project(1, receipt)
        assert projection["facts"]["stamp_result"] == expected
        assert all(ref not in json.dumps(projection) for ref in refs)
        assert "1395000000" not in json.dumps(projection)
        assert Report.model_validate_json(report.model_dump_json()) == report
        data = report.model_dump(mode="json")
        data["stamp_trace"]["paths"][0]["stages"][0]["first"]["header_ns"] = "1"
        with pytest.raises(ValidationError, match="Stamp trace differs"):
            Report.model_validate_json(json.dumps(data))
    assert outputs[0] == outputs[1] == outputs[2]


@pytest.mark.parametrize("chain", CHAINS)
def test_walk_only_declared_command_stages(tmp_path, chain):
    roles = tuple(r.value for r in chain[:-1])
    rows = [
        (1200 + 50 * t + 5 * i, r, 1190 + (50 * t if i == 0 else 0), float(t))
        for i, r in enumerate(roles)
        for t in (0, 1)
    ]
    report = stamp_trace(write_case(tmp_path / "custom", rows, roles), READER)
    assert report.command_roles == chain[:-1]
    path = report.paths[0]
    assert path.divergence == EDGES[chain[0], chain[1]]
    assert tuple(s.role for s in path.stages) == chain[:-1]


@pytest.mark.parametrize(
    ("inputs", "expected"),
    [
        ([*INPUT, (1230, "upstream", 1225, 0.3)], "multiple_inputs"),
        ([(1210, "upstream", 1190, 0.1)], "ambiguous_order"),
        ([(1240, "upstream", 1190, 0.1)], "insufficient_history"),
        ([(1030, "upstream", 1020, 0.1)], "sample_gap"),
        ([(1200, "upstream", 1191, 0.2)], "different_stamp"),
        ([(1200, "upstream", 1201, 0.2)], "future_header"),
        (INPUT[:1], "single_input"),
    ],
)
def test_do_not_invent_an_edge(tmp_path, inputs, expected):
    trace = stamp_trace(write_case(tmp_path / "ambiguous", inputs + OUTPUT, DIRECT), READER)
    path = trace.paths[0]
    assert path.outcome == expected and path.divergence is None


def test_gap_in_the_declared_chain_is_not_bypassed(tmp_path):
    trace = stamp_trace(write_case(tmp_path / "missing", INPUT + OUTPUT), READER)
    result = trace.paths[0]
    assert result.checked_role == Role.SMOOTHED and result.outcome == "missing_stage"
    assert len(result.stages) == 1 and result.divergence is None


def test_header_clock_declarations_and_history(tmp_path):
    path = write_case(tmp_path / "local", INPUT + OUTPUT, DIRECT)
    doc = json.loads(path.read_bytes())
    doc["window"]["start_ns"] = "1230000000"
    path.write_text(json.dumps(doc))
    assert not stamp_trace(path, READER).paths
    doc["history_ns"] = "50000000"
    path.write_text(json.dumps(doc))
    assert stamp_trace(path, READER).paths[0].outcome == "downstream_repeat"
    doc["role_clocks"]["upstream"]["header_on_log_clock"] = False
    path.write_text(json.dumps(doc))
    trace = stamp_trace(path, READER)
    assert trace.comparable and trace.paths[0].outcome == "unverified_header_clock"


@pytest.mark.parametrize(
    ("log", "stamp", "kind"), [(1210, 1190, "log_conflict"), (1260, 1180, "header_regression")]
)
def test_conflict_blocks_tracing(tmp_path, log, stamp, kind):
    path = write_case(
        tmp_path / "blocked", INPUT + OUTPUT[:1] + [(log, "output", stamp, 0.1)], DIRECT
    )
    trace = stamp_trace(path, READER)
    assert not trace.comparable and trace.paths[0].trigger == kind
    assert trace.paths[0].outcome == "clock_blocked"
    assert trace.paths[0].divergence is None and len(trace.paths[0].stages) == 1


def test_cli_counts_only_comparable_adjacent_events(tmp_path, capsys):
    rows = INPUT[:1] + OUTPUT + [(1270, "output", 1190, 0.0)]
    path = write_case(tmp_path / "multiple", rows, DIRECT)
    assert execute(["stamp-trace", str(path), "--json"], READER) == 0
    result = json.loads(capsys.readouterr().out)
    (group,) = result["paths"]
    assert group["count"] == 2 and group["outcome"] == "single_input"
    frame = group["stages"][-1]["second"]
    assert (
        execute(
            ["locate", str(path), frame["evidence_id"], "--run-id", result["run_id"], "--json"],
            READER,
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["sample"]["ordinal"] == 1

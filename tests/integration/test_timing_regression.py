"""Portable reference replay, independent guards and CI failure semantics."""

import json
import sys
from pathlib import Path
from xml.etree import ElementTree as XML

import pytest
from pydantic import ValidationError

from nav2_triage.adapters.experiments.local import LocalTiming
from nav2_triage.adapters.experiments.timing_worker import compute
from nav2_triage.application.experiments import regression, timelines
from nav2_triage.application.experiments.contracts import TimingResult
from nav2_triage.application.experiments.runtime import WorkerFailure
from nav2_triage.application.experiments.suite import RegressionReport, TimingReference, TimingSuite
from nav2_triage.application.inspect import load_document
from nav2_triage.application.ports import InputError
from nav2_triage.bootstrap import main
from nav2_triage.interfaces.regression_report import export

FIXTURES = Path(__file__).resolve().parents[2] / "examples/regression"
SUITE = load_document(FIXTURES / "scans.json", TimingSuite)
REF = load_document(FIXTURES / "dev27.json", TimingReference)


class Runner:
    def __init__(self, problem=None):
        self.calls = 0
        self.problem = problem
        self.pinned = LocalTiming().engine()

    def engine(self):
        if self.problem == "missing":
            raise OSError
        return self.pinned

    def execute(self, data, cancelled, *, expected):
        assert expected is self.pinned and not cancelled()
        self.calls += 1
        if self.calls == 1 and self.problem:
            if self.problem == "incorrect":
                return REF.rows[-1].normal
            raise WorkerFailure(self.problem)
        return TimingResult.model_validate(compute(data.model_dump()))


def test_prior_report_never_replaces_a_fresh_run():
    previous = load_document(FIXTURES / "dev28-report.json", RegressionReport)
    worker = Runner()
    current = regression.regress(SUITE, REF, worker, "build", prior=previous)
    assert worker.calls == 24 and current.exit_code == 0
    assert current.reproduction.prior_version == previous.version
    failed = regression.regress(SUITE, REF, Runner("deadline"), "build", prior=previous)
    assert failed.exit_code == 3
    first = previous.cases[0].model_copy(update={"observed": None})
    for update in (
        {"status": "regression"},
        {"cases": (first, *previous.cases[1:])},
        {"reference_sha256": "0" * 64},
    ):
        with pytest.raises(InputError, match=r"Prior|passing"):
            regression.regress(
                SUITE, REF, worker, "build", prior=previous.model_copy(update=update)
            )
    assert worker.calls == 24


def test_replay_and_snapshot(tmp_path):
    worker = Runner()
    report = regression.regress(SUITE, REF, worker, "build")
    assert worker.calls == 24 and report.exit_code == 0
    assert report.snapshot().rows == REF.rows
    assert report.cases[-1].observed.after == {"arrival_gap": 1, "late_on_arrival": 1}
    assert "scans" not in report.model_dump()["cases"][0]["observed"]
    export(report, tmp_path)
    assert not (tmp_path / "reference.json").exists()
    with pytest.raises(FileExistsError):
        export(report, tmp_path)


def test_baseline_mismatch_rejected_before_execution():
    worker = Runner()
    for altered in (
        REF.model_copy(update={"suite_sha256": "0" * 64}),
        REF.model_copy(update={"rows": REF.rows[::-1]}),
    ):
        with pytest.raises(InputError, match="same ordered suite"):
            regression.regress(SUITE, altered, worker, "test")
    assert worker.calls == 0


def test_regression_is_visible_and_cannot_be_recorded(tmp_path):
    first = REF.rows[0].model_copy(update={"candidate": REF.rows[0].original})
    reference = REF.model_copy(update={"rows": (first, *REF.rows[1:])})
    report = regression.regress(SUITE, reference, Runner(), "next")
    assert report.exit_code == 1 and report.cases[0].changed == ("candidate",)
    assert report.cases[0].reason == "reference_drift"
    with pytest.raises(ValueError):
        report.snapshot()
    export(report, tmp_path)
    assert XML.parse(tmp_path / "junit.xml").getroot().get("failures") == "1"
    assert "candidate" in (tmp_path / "index.html").read_text("utf8")


@pytest.mark.parametrize(
    ("problem", "code", "reason"),
    [
        ("missing", 3, "sandbox_unavailable"),
        ("deadline", 3, "deadline"),
        ("engine_changed", 3, "engine_changed"),
        ("incorrect", 1, "invalid_output"),
    ],
)
def test_failures(problem, code, reason, tmp_path):
    result = regression.regress(SUITE, REF, Runner(problem), "build")
    assert result.exit_code == code and result.cases[0].reason == reason
    export(result, tmp_path)
    assert (
        XML.parse(tmp_path / "junit.xml").find(
            "testcase/error" if code == 3 else "testcase/failure"
        )
        is not None
    )


def test_non_reproduction_blocks_recording(tmp_path):
    doc = SUITE.model_dump(mode="json")
    doc["cases"][0]["timing"]["timeout_ns"] = "9999999999"
    result = regression.regress(
        TimingSuite.model_validate_json(json.dumps(doc)), None, Runner(), "build"
    )
    assert result.exit_code == 4 and result.cases[0].reason == "short_window"
    export(result, tmp_path)
    assert not (tmp_path / "reference.json").exists()
    assert XML.parse(tmp_path / "junit.xml").getroot().get("skipped") == "1"


def test_record_does_not_waive_protection(monkeypatch):
    original = timelines.advance_repeats

    def erase_delays(data):
        if data == SUITE.cases[-1].timing:
            return data.model_copy(update={"scans": tuple((a, a) for a, _ in data.scans)}), 1, False
        return original(data)

    monkeypatch.setattr(timelines, "advance_repeats", erase_delays)
    result = regression.regress(SUITE, None, Runner(), "next")
    assert result.exit_code == 1 and result.cases[-1].reason == "guard_changed"


def test_suite_requires_distinct_recoveries_and_guards():
    for key, value in [
        ("name", "a03-repeated"),
        ("goal", "late"),
        ("timing", SUITE.cases[0].timing),
    ]:
        doc = SUITE.model_dump()
        doc["cases"][1][key] = value
        with pytest.raises(ValidationError):
            TimingSuite.model_validate(doc)


def test_cli_round_trip(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        LocalTiming,
        "execute",
        lambda self, data, cancelled, *, expected: TimingResult.model_validate(
            compute(data.model_dump())
        ),
    )

    def command(folder, *args):
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "nav2-triage",
                "experiment",
                "regress",
                str(FIXTURES / "scans.json"),
                "--json",
                "-o",
                str(tmp_path / folder),
                *args,
            ],
        )
        return main(), json.loads(capsys.readouterr().out)

    assert command("none")[0] == 2
    assert command("record", "--record")[0] == 0
    base = ["--baseline", str(tmp_path / "record/reference.json")]
    assert command("both", "--record", *base)[0] == 2
    assert command("new", *base)[0] == 0
    assert command("new", *base)[1]["code"] == "output_exists"
    monkeypatch.setattr(LocalTiming, "engine", Runner("missing").engine)
    assert command("failed", *base)[0] == 3

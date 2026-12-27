import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "examples/incidents"
STALE = CASES / "stale.json"


def invoke(*args, code=0):
    result = subprocess.run(["nav2-triage", *args, "--json"], capture_output=True, timeout=25)
    assert result.returncode == code and not result.stderr, (result.stdout, result.stderr)
    return json.loads(result.stdout)


def test_report_from_archive(tmp_path):
    db = tmp_path / "archive.sqlite"
    output = tmp_path / "报告.html"
    saved = invoke("investigate", STALE, "--db", db)
    args = ("--db", db, "--run-id", saved["trace"]["run_id"], "-o", output)
    report = invoke("report", STALE, *args)
    assert report["investigation"] == saved
    assert report["diagnosis"]["observation"]["scan_age_ns"] == "585000000"
    html = output.read_text("utf-8")
    assert json.loads(html.split('id="report-data">')[1].split("</script>")[0]) == report
    assert invoke("report", STALE, *args, code=2)["code"] == "output_exists"
    assert invoke("report", CASES / "protection.json", *args, code=2)["code"] == "snapshot_changed"
    assert output.read_text("utf-8") == html
    assert len(invoke("history", "--db", db)["runs"]) == 1


@pytest.mark.parametrize("mode", ["db", "run-id", "extension"])
def test_invalid_report_options(mode, tmp_path):
    path = tmp_path / "unused.sqlite"
    args = {"db": ["--db", path], "run-id": ["--run-id", "1" * 32], "extension": ["-o", path]}
    assert invoke("report", STALE, *args[mode], code=2)["code"] == (
        "invalid_output" if mode == "extension" else "usage"
    )
    assert not path.exists()


def test_incomparable_snapshot():
    report = invoke("report", CASES / "uncertain.json")
    assert report["diagnosis"]["decision"]["reason"] == "time_not_comparable"
    assert report["snapshot"]["clock"]["comparable"] is False
    assert all(row["log_minus_header_ns"] is None for row in report["snapshot"]["evidence"])


def test_failed_trace_cannot_publish_a_baseline(tmp_path):
    db = tmp_path / "failure.sqlite"
    failed = invoke("investigate", STALE, "--db", db, "--max-tools", "0", code=3)
    report = invoke("report", STALE, "--db", db, "--run-id", failed["trace"]["run_id"])
    assert report["investigation"] == failed
    assert report["diagnosis"] is None

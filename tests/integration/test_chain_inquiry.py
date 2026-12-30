"""Real isolated Jazzy capture, controlled handoffs, and bounded offline sessions."""

import json
import shutil
from copy import deepcopy
from pathlib import Path

import pytest

from evals.chain.audit import ARCHIVE, grade, load
from evals.chain.inquiry import Rules, investigate
from evals.chain.session import Session
from evals.chain.snapshot import load_snapshot
from scripts.chain_inquiry import run

SAMPLE = Path(__file__).resolve().parents[2] / "examples/chain"


def test_real_graph_and_two_handoffs(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    result = run(tmp_path / "offline")
    fixed, adaptive = (result["policies"][key] for key in ("fixed", "adaptive"))
    assert fixed["lab_reads"] == 70 and adaptive["lab_reads"] == 38
    for policy in (fixed, adaptive):
        assert policy["lab_passed"] == 14 and policy["handoff_passed"] == 2
        assert policy["overclaims"] == policy["failed_runs"] == 0
    rows = adaptive["rows"]
    assert (
        rows["b0"]["observed"]["traffic"]
        == rows["d0"]["observed"]["traffic"]
        == rows["f0"]["observed"]["traffic"]
    )
    assert [rows[k]["claim"] for k in ("b0", "d0", "f0")] == [
        "input_topic",
        "inactive",
        "input_type",
    ]
    assert rows["mixed"]["claim"] == "conflict" and rows["missing"]["claim"] == "unresolved"
    assert "driver" not in rows["b0"]["order"]
    assert (tmp_path / "offline/report.md").is_file()


def test_session_sees_only_selected_material(tmp_path):
    assert load_snapshot(SAMPLE) == load()["traces"]["c0"]
    requests = []
    choices = iter(["driver", "traffic", "smoother", "output_type"])

    def choose(request):
        requests.append(request)
        return next(choices)

    row = run(tmp_path / "session", snapshot=SAMPLE, exchange=choose)
    assert requests[0]["seen"] == {}
    assert list(requests[1]["seen"]) == ["driver"]
    assert "driver" not in requests[1]["available"]
    assert all(set(r) == {"task", "available", "seen", "conclusions", "step"} for r in requests)
    assert row["proposed"] == row["claim"] == "output_type"
    assert len(row["references"]) == 3
    with pytest.raises(FileExistsError):
        run(tmp_path / "session", snapshot=SAMPLE, exchange=choose)


def test_lucky_guess_rejected_before_publication(tmp_path):
    responses = iter(["traffic", "output_type"])
    row = run(tmp_path / "guess", snapshot=SAMPLE, exchange=lambda _: next(responses))
    assert row["proposed"] == "output_type" and row["claim"] == "unresolved"
    raw = investigate(load_snapshot(SAMPLE), Session(lambda _: "output_type"))
    assert grade(raw, "c")["overclaim"]
    assert not grade(raw, "c")["passed"]


def test_corrupt_or_incomplete_evidence(tmp_path):
    folder = shutil.copytree(SAMPLE, tmp_path / "snap")
    (folder / "driver.json").write_text('{"input":"x","input":"y","type":"Twist"}')
    with pytest.raises(ValueError):
        load_snapshot(folder)
    snapshot = deepcopy(load()["traces"]["c0"])
    snapshot["matched"][1] = 1
    assert investigate(snapshot, Rules())["claim"] == "conflict"
    snapshot["matched"][1] = 2
    assert investigate(snapshot, Rules())["claim"] == "unresolved"
    data = json.loads(ARCHIVE.read_bytes())
    data["traces"]["b0"]["traffic"]["received"] = 2
    path = tmp_path / "wrong.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="reproduce"):
        load(path)


@pytest.mark.parametrize("choice", ["read_key", "../runtime.json", "controller"])
def test_refuse_unknown_or_repeated_actions(choice):
    row = investigate(load_snapshot(SAMPLE), Session(lambda _: choice))
    assert row["status"] == "failed" and row["claim"] is None
    assert row["order"] == (["controller"] if choice == "controller" else [])

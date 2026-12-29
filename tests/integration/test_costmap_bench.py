"""Replay the published component traces, including deliberately broken repairs."""

import json
import shutil
from pathlib import Path

import pytest

from scripts.costmap_bench.evaluate import classify, evaluate, run
from scripts.costmap_bench.protocol import FILES, REVISIONS, digest, stage_sources

ROOT = Path(__file__).resolve().parents[2] / "evals/p3"
ARCHIVE = ROOT / "k7"


def test_tied_to_selection_and_verified_sources(tmp_path):
    ref = json.loads((ROOT / "references.json").read_bytes())["cases"]["k7"]
    for arm, revision in REVISIONS.items():
        assert ref[arm] == revision
        assert set(ref["changed"]) == FILES[arm].keys()
    cached = tmp_path / "before" / next(iter(FILES["before"]))
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"wrong source")
    with pytest.raises(ValueError, match="Unexpected input"):
        stage_sources(tmp_path / "out", tmp_path)


def test_replay_rejects_both_incomplete_repairs(tmp_path):
    report = tmp_path / "report.html"
    assert run(ARCHIVE, True, report)
    data = report.read_text("utf-8")
    assert data.count("<details>") == 40
    review, trials = evaluate(ARCHIVE)
    assert len(trials) == 40
    assert review["accepted_repairs"] == ["after"]
    assert review["inconclusive"] == 0
    assert {r["outcome"] for r in review["trials"]} == {
        "ok",
        "missing_both",
        "missing_raw",
        "full_instead_of_delta",
    }


def test_no_credit_for_observer_contamination_short_window_or_bad_payload():
    _, trials = evaluate(ARCHIVE)
    row = next(t for t in trials if t["arm"] == "before" and t["mode"] == "late")
    row["arm"] = "after"
    assert classify(row) == "missing_both"
    initial, join, delta, resize = row["events"]
    row["events"] = [join, initial, delta, resize]
    assert classify(row) == "inconclusive"
    row["events"] = [initial, join, delta, resize]
    initial["matches"][0][1] = 1
    assert classify(row) == "inconclusive"
    initial["matches"][0][1] = 0
    initial["elapsed_ms"] = 2
    assert classify(row) == "inconclusive"
    initial["elapsed_ms"] = 501
    delta["samples"][0][-1] = [0]
    assert classify(row) == "bad_delta"
    resize["samples"] = []
    assert classify(row) == "recovery_failed"


def test_evidence_and_schedule_both_checked(tmp_path):
    dest = shutil.copytree(ARCHIVE, tmp_path / "copy")
    raw = dest / "trials.jsonl"
    lines = raw.read_bytes().splitlines(keepends=True)
    lines[1] = lines[0]
    raw.write_bytes(b"".join(lines))
    with pytest.raises(ValueError, match="Evidence mismatch: trials"):
        evaluate(dest)
    path = dest / "capture.json"
    meta = json.loads(path.read_bytes())
    meta["trials"] = digest(raw)
    path.write_text(json.dumps(meta))
    with pytest.raises(ValueError, match="Wrong trial"):
        evaluate(dest)

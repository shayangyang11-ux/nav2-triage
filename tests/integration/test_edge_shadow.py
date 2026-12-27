"""EA-003: causal input, pinned model, fail-closed shadow and paired evidence."""

import json
from hashlib import sha256

import pytest

from edge.linear import LinearDetector, Model
from edge.sensing import Features, Tick, ticks
from evals.edge_retention import Limits
from evals.edge_shadow import compare
from nav2_triage.domain.retention import WindowConfig
from scripts.compare_edge import PIN, REFERENCE, run
from scripts.evaluate_edge import recordings_with_odometry
from scripts.fit_edge import fit
from scripts.retain_edge import DEFAULT, unpack_demo


def test_features_are_causal_and_bounded():
    events = list(
        ticks([(0, 1), (100, 2), (200, 3), (300, 4)], [0, 100, 299, 300, 501], 0, 501, 100)
    )
    assert events[:2] == [Tick(0, None, None), Tick(0, 1, None)]
    assert events[-3:] == [Tick(300, 4, 299), Tick(400, None, 300), Tick(500, None, 300)]
    extractor = Features()
    for t in events:
        result = extractor.step(t)
    assert result.values == (2.0, 0.2, 2.0, 0.0)
    with pytest.raises(ValueError):
        extractor.step(Tick(499, None, None))
    with pytest.raises(ValueError):
        extractor.step(Tick(500, None, 500))
    for t in range(501, 1500):
        extractor.step(Tick(t, t, None))
    assert len(extractor.intervals) == 9


def test_reference_is_reproducible_and_requires_matching_pin(tmp_path):
    data = fit()
    assert data == REFERENCE.read_bytes()
    assert sha256(data).hexdigest() == PIN
    with pytest.raises(ValueError):
        Model.load(REFERENCE, "0" * 64)
    p = tmp_path / "model.json"
    for bad in (
        {"bias": float("nan")},
        {"weights": [True] * 4},
        {"version": "latest"},
        {"features": []},
        {"command": "exit"},
    ):
        data = json.dumps({**json.loads(REFERENCE.read_bytes()), **bad}).encode()
        p.write_bytes(data)
        with pytest.raises(ValueError):
            Model.load(p, sha256(data).hexdigest())


def test_cold_start_dedup_and_recovery():
    detector = LinearDetector(Model.load(REFERENCE, PIN))
    assert detector.step(Tick(0, 100, None)) is None
    assert detector.step(Tick(500, None, 499)) is None
    for at in range(600, 1700, 100):
        detector.step(Tick(at, at, at - 1))
    assert detector.step(Tick(2200, None, 2199)) == "arrival_gap"
    assert detector.step(Tick(2300, None, 2299)) is None
    assert detector.step(Tick(2300, 1600, 2299)) is None
    assert detector.step(Tick(2900, None, 2899)) == "arrival_gap"


@pytest.fixture
def demo(tmp_path):
    root = tmp_path / "src"
    root.mkdir()
    unpack_demo(root)
    return root


def test_paired_evaluation_and_integrity(demo, tmp_path):
    out = tmp_path / "report"
    report = run([demo], out)
    assert report["authoritative"] == "rules"
    assert report["summary"]["fallback_recordings"] == 0
    for key in ("rules", "candidate"):
        result = report["summary"][key]
        assert result["retained"] == result["hits"] == 4
        assert result["false_alarms"] == 0
        assert result["partial"] == 4
    probes = report["synthetic_probes"]
    assert probes[0]["rules"]["alerts"] and not probes[0]["calibrated"]["alerts"]
    assert probes[2]["candidate"]["alerts"][0]["at_ms"] == probes[2]["gap_ms"][1]
    assert probes[2]["candidate"]["gap_delay_ms"] is None
    assert probes[2]["rules"]["gap_delay_ms"] == 300
    assert run([demo], out, verify=True) == report
    evidence = out / "recording-01/candidate/episode-1/incident.json"
    evidence.write_bytes(b"{}")
    with pytest.raises(ValueError, match="Evidence mismatch"):
        run([demo], out, verify=True)


def test_wrong_model_preserves_rule_evidence_without_candidate_credit(demo, tmp_path):
    out = tmp_path / "fallback"
    summary = run([demo], out, pin="f" * 64)["summary"]
    assert summary["candidate"] is None
    assert summary["fallback_recordings"] == 2
    assert summary["rules"]["retained"] == 4
    assert not list(out.glob("*/candidate"))


def test_failed_inference_discards_earlier_predictions(demo, tmp_path):
    class Broken:
        def __init__(self):
            self.calls = 0

        def step(self, _tick):
            self.calls += 1
            if self.calls == 2:
                raise RuntimeError("unavailable")
            return "arrival_gap"

    record, peer = next(recordings_with_odometry(demo))
    config = WindowConfig.model_validate_json(DEFAULT.read_bytes())
    result, _ = compare(record, peer, Broken, config, Limits(), tmp_path, False)
    assert result["fallback"] == "inference_failed" and result["candidate"] is None
    assert len(result["rules"]["clips"]) == 2
    assert not (tmp_path / "candidate").exists()

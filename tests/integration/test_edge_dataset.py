"""EA-007: evidence separation, review history, paired model decisions and reproduction."""

from hashlib import sha256

import pytest

from evals.edge_gate import CANDIDATE, CANDIDATE_PIN, compare, evaluate, gate
from evals.edge_library import Event, Review, Sample, add, append, load, snapshot, transaction
from evals.edge_sources import station
from scripts.edge_dataset import run
from scripts.edge_station import build
from scripts.fit_edge import fit


def example():
    return Sample(
        recording="1" * 64,
        archive="2" * 64,
        device="device-1",
        origin="field",
        case="a" * 32,
        revision="b" * 32,
        length_ms=2000,
        frames=tuple((t, t + 1) for t in range(0, 2000, 100)),
        odometry=tuple(range(0, 2000, 40)),
    )


def test_station_binding_and_blind_sheet(tmp_path):
    path = tmp_path / "station"
    link = build(path)
    sample = station(path, link["edge_sha256"])
    assert sample.origin == "lab" and sample.recording == link["recording_sha256"]
    with pytest.raises(ValueError, match="fixture"):
        station(path, link["edge_sha256"], "field")
    db = tmp_path / "local.sqlite"
    key = add(db, sample)
    out = tmp_path / "report"
    result = run(out, library=db)
    assert result["rows"][0]["scores"] == {}
    page = (out / f"review-{key}.html").read_text("utf8")
    assert key in page and "alerts" not in page and sample.case not in page
    assert "candidate" not in page and sample.device not in page


def test_history_and_dedup(tmp_path):
    db = tmp_path / "local.sqlite"
    sample = example()
    key = add(db, sample)
    with pytest.raises(ValueError, match="Duplicate"):
        add(
            db,
            sample.model_copy(
                update={
                    "device": "other",
                    "recording": "4" * 64,
                    "frames": tuple((t, s + 300) for t, s in sample.frames),
                }
            ),
        )
    review = Review(
        sample=key,
        previous=None,
        reviewer="annotator",
        reference="source",
        verdict="uncertain",
        events=(),
    )
    head = append(db, review)
    report = evaluate(snapshot(db))
    assert "unresolved_field" in report["gate"]["reasons"]
    assert report["groups"]["field"]["scored"] == 0
    with pytest.raises(ValueError, match="stale"):
        append(db, review)
    clean = review.model_copy(update={"previous": head, "verdict": "clean"})
    for a, b in ((1000, 999), (1400, 2100)):
        with pytest.raises(ValueError, match="interval"):
            append(
                db,
                clean.model_copy(
                    update={
                        "verdict": "events",
                        "events": (Event(kind="arrival_gap", start_ms=a, end_ms=b),),
                    }
                ),
            )
    append(db, clean)
    with transaction(db, write=True) as conn:
        assert load(conn, key) == (sample, [review, clean])
        conn.execute("UPDATE reviews SET digest=? WHERE ordinal=1", ("e" * 64,))
    with pytest.raises(ValueError, match="history"):
        list(snapshot(db))


def test_two_devices_and_field_gain_required():
    rows = []
    for device in ("dev-1", "dev-2"):
        for verdict in ("clean", "events"):
            rows.append(
                {
                    "device": device,
                    "origin": "field",
                    "scores": {"mock": True},
                    "flags": [],
                    "verdict": verdict,
                    "events": []
                    if verdict == "clean"
                    else [{"kind": "arrival_gap"}, {"kind": "header_repeated"}],
                }
            )
    assert gate(rows)["reasons"] == ["no_field_gain"]
    rows[1]["flags"] = ["gain_vs_current"]
    assert gate(rows[:-1])["status"] == "blocked"
    assert gate(rows)["status"] == "review_required"
    rows[0]["flags"] = ["candidate_false_alarm"]
    assert gate(rows)["reasons"] == ["field_error"]
    assert compare(
        {"delays_ms": [100, 401], "false_alarms": []}, {"delays_ms": [200, 300], "false_alarms": []}
    ) == (True, True)


def test_demo_and_reproduction(tmp_path):
    data = fit(candidate=True)
    assert data == CANDIDATE.read_bytes() and sha256(data).hexdigest() == CANDIDATE_PIN
    out = tmp_path / "report"
    result = run(out, demo=True)
    assert result["groups"]["simulation"]["scored"] == 2
    assert result["groups"]["field"]["total"] == 0
    assert result["gate"]["status"] == "blocked"
    assert result == run(out, demo=True, verify=True)
    (out / "evaluation.json").write_text("{}")
    with pytest.raises(ValueError, match="mismatch"):
        run(out, demo=True, verify=True)

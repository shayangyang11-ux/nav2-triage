"""EA-002: budget decisions, source isolation and reproducible incident export."""

import pytest
from mcap.reader import make_reader

from edge.episodes import Allocation, EpisodeBudget, Interval
from evals.edge_clips import TOPICS, export_clips
from evals.edge_retention import Limits, coverage
from evals.edge_timing import Label
from nav2_triage.domain.retention import WindowConfig
from scripts.evaluate_edge import recordings
from scripts.retain_edge import DEFAULT, run, unpack_demo


def test_union_clipping_rejections_and_clock():
    p = EpisodeBudget(10, 90, pre_ms=10, post_ms=10, max_windows=2, max_duration_ms=45)
    assert p.offer(10) == Allocation("open", 0, 10)
    assert p.offer(10) == Allocation("covered", 0, 0)
    assert p.offer(15) == Allocation("extend", 0, 5)
    assert p.offer(35) == Allocation("extend", 0, 20)
    assert p.offer(46) == Allocation("duration_limit", None, 0)
    assert p.offer(60) == Allocation("duration_limit", None, 0)
    assert p.windows == (Interval(10, 45, 4),)
    assert p.used_ms == 35
    with pytest.raises(ValueError):
        p.offer(40)
    with pytest.raises(ValueError):
        p.offer(90)
    with pytest.raises(ValueError):
        Limits(max_windows=True)
    with pytest.raises(ValueError):
        Limits(max_mcap_bytes=0)
    p = EpisodeBudget(0, 50, pre_ms=10, post_ms=10, max_windows=1, max_duration_ms=20)
    assert p.offer(45) == Allocation("open", 0, 15)
    assert p.offer(49) == Allocation("covered", 0, 0)
    assert p.windows == (Interval(35, 50, 2),)


def test_only_observed_response_and_prior_scan_in_same_file_count():
    label = Label("arrival_gap", 100, 200, 150)
    c = {
        "start_ms": 50,
        "end_ms": 151,
        "index": 0,
        "status": "saved",
        "first_scan_ms": 99,
        "responses_ms": [150],
    }
    assert coverage(label, [c])["covered_by"] == 0
    assert coverage(Label("arrival_gap", 100, 200), [c])["reason"] == "unknown_response"
    assert coverage(label, [dict(c, end_ms=150)])["reason"] == "outside_windows"
    assert coverage(label, [dict(c, first_scan_ms=100)])["reason"] == "missing_prior_scan"
    assert coverage(label, [dict(c, responses_ms=[151])])["reason"] == "missing_response"


@pytest.fixture
def demo(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    unpack_demo(src)
    return [src], WindowConfig.model_validate_json(DEFAULT.read_bytes())


def test_changed_source_does_not_publish_even_an_early_clip(demo, tmp_path):
    identity, _, _, source = next(recordings(demo[0][0]))
    identity["recording_sha256"] = "0" * 64
    out = tmp_path / "unverified"
    with pytest.raises(ValueError, match="Mission changed"):
        export_clips(source, identity, [Interval(4102, 6102)], 1048576, out, False)
    assert not out.exists()


def test_export_verify_and_reject_corruption(demo, tmp_path):
    out = tmp_path / "result"
    report = run(*demo, Limits(), out, workbench=True)
    s = report["summary"]
    assert s["events"] == s["hits"] == s["retained"] == s["partial"] == s["clips"] == 4
    assert s["first_window_coverage"] == 2
    assert not s["false_alarms"]
    assert (out / "workbench.sqlite").is_file()
    assert run(*demo, Limits(), out, verify=True) == report
    with pytest.raises(FileExistsError):
        run(*demo, Limits(), out)
    path = out / "recording-01/episode-1/incident.mcap"
    with path.open("rb") as stream:
        channels = {c.topic for _, c, _ in make_reader(stream).iter_messages()}
        assert channels == set(TOPICS.values())
        assert not channels.intersection({"/bench/event", "/truth"})
    path.write_bytes(path.read_bytes()[:-1])
    with pytest.raises(ValueError, match="Evidence mismatch"):
        run(*demo, Limits(), out, verify=True)


@pytest.mark.parametrize(
    ("limits", "reason"),
    [(Limits(max_mcap_bytes=160000), "byte_limit"), (Limits(max_windows=1), "refused_alarms")],
)
def test_budget_keeps_first_window_without_partial_files(demo, tmp_path, limits, reason):
    out = tmp_path / "result"
    report = run(*demo, limits, out)
    s = report["summary"]
    assert s["hits"] == 4
    assert s[reason] == s["clips"] == s["retained"] == 2
    for row in report["trials"]:
        assert sum(c["bytes"] for c in row["clips"]) <= limits.max_mcap_bytes
    assert not list(out.glob("*/episode-2"))
    (out / "recording-01/episode-2").mkdir()
    with pytest.raises(ValueError, match="Unexpected episode"):
        run(*demo, limits, out, verify=True)

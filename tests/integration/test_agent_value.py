"""P2-C paired scoring. Synthetic turns only. Never load credentials or network files."""

from dataclasses import replace

import pytest

from evals import location_value as value
from evals import nav2_agent as agent
from evals import probe_value
from evals.nav2_review import KEY
from evals.nav2_search import INCIDENTS, Search, Window
from evals.stamp_cases import Panel, Probe
from evals.value_view import _source
from evals.visible_policy import locate, select_files
from nav2_triage.harness.protocol import Usage
from scripts import agent_value as cli


def searches():
    return [
        Search("velocity", {target: "int velocity = 1;\n" * 345, "zz.cpp": "int velocity = 2;"})
        for _, target, _, _ in KEY.values()
    ]


def turn(action):
    return agent.Turn(
        status="ok",
        action=action,
        request_sha256="1" * 64,
        usage=Usage(input_tokens=10, output_tokens=1, cost_microusd=0, cost_microcny=28),
    )


def test_only_disclosed_evidence_can_rank():
    catalog = {1: ["a.cpp", ["getSpeed"]], 2: ["b.cpp", ["count"]], 0: ["c.cpp", ["check"]]}
    for strong in (False, True):
        pair = select_files("count speed", catalog, enhanced=strong)
        assert set(pair) == {1, 2}
        windows = [Window(1, 25, ("// speed", "int velocity;")), Window(2, 97, ("int speed;",))]
        assert locate("speed", windows, enhanced=strong) == (2, 97)
        assert locate("unknown", windows, enhanced=strong) is None


def test_paired_view_and_partial_campaign_accounting(monkeypatch):
    items = searches()
    monkeypatch.setattr(agent, "load", lambda _: items)
    select = turn(agent.Pair(first=0, second=1))
    pick = turn(agent.Location(file=0, line=32, mechanism="<script>", probe="review"))
    unavailable = agent.Turn(status="unavailable", request_sha256="2" * 64)
    monkeypatch.setattr(agent, "campaign", lambda *_: [(0, select), (0, pick), (1, unavailable)])
    result = value.evaluate(None, "example")
    summary = result["summary"]["agent"]
    assert summary["nearby"] == 1 and summary["exact"] == 0
    assert summary["cited"] == 1 and summary["abstained"] == 2
    assert summary["requests"] == 3 and summary["cost_microcny"] is None
    rows = result["cases"][0]["methods"]
    assert rows["hybrid"]["view_sha256"] == rows["agent"]["view_sha256"]
    assert rows["hybrid"]["cost_microcny"] == 28 and rows["agent"]["cost_microcny"] == 56
    assert rows["enhanced"]["tokens"] == 0
    assert result["comparisons"][-1]["metrics"]["nearby"]["gains"] == [1]
    assert "&lt;script&gt;" in _source(result)
    assert "agent" not in value.evaluate(None)["summary"]


def test_no_location_outside_budget(monkeypatch):
    item = searches()[0]
    select = turn(agent.Pair(first=0, second=1))
    pick = turn(agent.Location(file=0, line=999, mechanism="x", probe="check"))
    with pytest.raises(ValueError, match="undisclosed"):
        value.case(item, next(iter(INCIDENTS)), [select, pick])
    monkeypatch.setattr(item, "inspect", lambda _: [Window(0, 1, ("v" * 25500,))])
    with pytest.raises(ValueError, match="budget"):
        value.case(item, next(iter(INCIDENTS)), None)


def demo():
    probes = tuple(
        Probe(
            frames=(("80", "42"), ("150", "124")), published_ns="150", evidence_sha256=str(i) * 64
        )
        for i in range(1, 5)
    )
    return Panel("demo", {}, probes)


def test_holdout_can_overturn_a_claim_and_is_not_available_in_advance():
    p = demo()
    contradicted = replace(p, controls=(p.probes[0].model_copy(update={"published_ns": "0"}),))
    clean, conflict = probe_value._compare(p), probe_value._compare(contradicted)
    for method, r in clean.items():
        assert r["verified_unique"] and not conflict[method]["verified_unique"]
        assert conflict[method]["refuted_by"] == [4]
        assert [h["probe"] for h in r["history"]] == [
            h["probe"] for h in conflict[method]["history"]
        ]


def test_local_only_replay_and_drift(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "examples", lambda: [demo()])
    folder = tmp_path / "run"
    result = cli.compare(folder)
    assert result["field"] is result["source"] is None
    assert result["new_requests"] == 0
    assert len(result["probes"]["masks"]) == 6
    for s in result["probes"]["mask_summary"].values():
        assert s["fully_cited"] == 6 and s["probes"] <= 12
    cli.compare(folder, verify=True)
    (folder / "value.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="mismatch"):
        cli.compare(folder, verify=True)
    with pytest.raises(ValueError, match="cache"):
        cli.compare(folder, record=tmp_path)


def test_unlabelled_runs_are_explicitly_excluded(monkeypatch, tmp_path):
    monkeypatch.setattr(
        cli, "replay", lambda *a: type("Report", (), {"limitations": ("no_root_cause",)})()
    )
    monkeypatch.setattr(cli, "observed", lambda r: {"outcomes": {"brief_zero": 2}})
    report = cli.field_review(tmp_path)
    assert (
        report["events"] > 0 and report["eligible"] == 0 and report["root_cause_accuracy"] is None
    )

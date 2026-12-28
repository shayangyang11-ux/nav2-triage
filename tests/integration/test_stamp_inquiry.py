"""Hypothesis selection, refutation, replay and project isolation."""

import json
import shutil
from dataclasses import replace
from hashlib import sha256

import pytest

from evals.stamp_cases import Panel, Probe, examples
from evals.stamp_compare import evaluate, next_check
from evals.stamp_inquiry import Selector, run
from evals.stamp_model import PROFILE, TrialModel, Turn, disclosure
from nav2_triage.adapters.storage.git_project import LocalGit
from nav2_triage.diagnostics.stamp_hypotheses import remaining
from nav2_triage.harness.protocol import Usage
from scripts.compare_stamps import compare
from scripts.make_project_example import create
from scripts.run_stamp_model import campaign


@pytest.fixture(scope="module")
def panels():
    return examples()


def test_active_archive_and_tied_probe_order(panels):
    report = evaluate(panels, stress=True)
    for key in ("greedy", "lookahead"):
        strategy = report["policies"][key]
        assert strategy["summary"]["verified"] == 3
        assert strategy["summary"]["probes"] == 5
        assert [r["claim"] for r in strategy["rows"]] == [
            "preserve",
            "first_frame",
            "advance_100ms",
        ]
        assert all(r["held_out"] >= 8 and not r["refuted_by"] for r in strategy["rows"])
    masks = report["masks"]
    assert len(masks) == 45
    for key, unique, sweep in (("greedy", 39, 992), ("lookahead", 43, 1032)):
        assert sum(m[key]["unique"] for m in masks) == unique
        assert sum(m[key]["inspections"] for m in masks) == 73
        assert sum(m[key]["order_matches"] for m in masks) == sweep
    both_delayed = next(m for m in masks if m["panel"] == 2 and m["hidden"] == (2, 5))
    assert both_delayed["lookahead"]["assessment"] == "ambiguous"


def test_unseen_control_refutes_even_a_supported_choice(panels):
    p = panels[0]
    perturbed = replace(p, controls=(p.controls[0].model_copy(update={"published_ns": "1"}),))
    result = run(perturbed, Selector(perturbed.table, True))
    assert result["claim"] == "preserve"
    assert result["assessment"] == "recheck" and result["refuted_by"] == [6]
    assert next_check(perturbed, result)["kind"] == "audit_alignment"


def test_repeated_probes_do_not_create_certainty(panels):
    case = panels[0]
    p = replace(case, probes=(case.probes[0],) * 3, controls=())
    r = run(p, Selector(p.table, True))
    assert r["claim"] == "ambiguous" and not r["verified_unique"]
    assert next_check(p, r)["kind"] == "new_replay"
    assert remaining(p.table, {"p0": 123}) == ()


def test_unjustified_conclusion_is_blocked_and_next_check_uses_visible_values_only(panels):
    p = panels[2]
    usage = Usage(input_tokens=100, output_tokens=20, cost_microusd=0, cost_microcny=360)
    steps = [Turn(selection=s, model=PROFILE.model, usage=usage) for s in ("p0", "p1", "h0")]
    r = run(p, TrialModel(p.table, steps))
    assert r["status"] == "failed" and r["rejected"] == 1 and not r["accepted"]
    assert next_check(p, r)["probe"] == "p2"
    assert next_check(p, r) == next_check(panels[0], r)


def test_local_project_cli_and_changed_binding(tmp_path, panels):
    if not shutil.which("git"):
        pytest.skip("Requires Git")
    repo = tmp_path / "independent"
    create(repo, modules=True)
    entry = "src/sensor/bridge.py"
    revision = LocalGit().snapshot(repo, "split-original", (entry,))
    # Synthetic operator declaration exercises the file contract, not a live run.
    data = dict(
        schema_version="stamp-observations/v1",
        entry=entry,
        commit=revision.commit,
        entry_sha256=sha256(revision.files[entry]).hexdigest(),
        topic="/demo/scan",
        reset_each_run=True,
        same_clock=True,
        probes=[p.model_dump() for p in panels[0].probes],
    )
    path = tmp_path / "obs.json"
    path.write_text(json.dumps(data), encoding="utf8")
    folder = tmp_path / "report"
    result = compare(folder, observations=path, repository=repo)
    assert result["scope"] == "operator_declared" and "deepseek" not in result["policies"]
    assert result == compare(folder, observations=path, repository=repo, verify=True)
    with pytest.raises(ValueError):
        compare(folder, observations=path, repository=repo, record=tmp_path)
    path.write_text(json.dumps(dict(data, entry_sha256="0" * 64)), encoding="utf8")
    with pytest.raises(ValueError, match="Git"):
        compare(folder, observations=path, repository=repo, verify=True)


def test_campaign_replay_never_needs_key(monkeypatch, tmp_path, panels):
    folder = tmp_path / "record"
    key = "local-dummy-token"
    monkeypatch.setenv(PROFILE.key_variable, key)
    bodies = []

    def send(profile, token, body, timeout):
        assert key.encode() not in body and token == key and timeout > 0
        assert len(body) <= 3072
        bodies.append(body)
        data = json.loads(body)
        view = json.loads(data["messages"][1]["content"])
        assert set(view) == {"predictions", "columns", "measured", "remaining"}
        seen = view["measured"]
        selection = (
            "p3"
            if not seen
            else "h1"
            if seen["p3"] == 1000000000
            else "p2"
            if len(seen) == 1
            else "h0"
            if seen["p2"] == 1000000000
            else "h4"
        )
        call = dict(
            type="function",
            function=dict(name="decide", arguments=json.dumps({"action": selection})),
        )
        message = dict(role="assistant", content="never persist this", tool_calls=[call])
        return json.dumps(
            dict(
                model=profile.model,
                choices=[dict(finish_reason="tool_calls", message=message)],
                usage=dict(prompt_tokens=200, completion_tokens=20, total_tokens=220),
            )
        ).encode()

    connect = TrialModel.campaign
    monkeypatch.setattr(TrialModel, "campaign", lambda p, a: connect(p, a, send))
    approval = disclosure(panels)["approval"]
    rows = campaign(folder, panels, approval=approval)
    assert len(bodies) == 8 and bodies[0] == bodies[3] == bodies[5]
    assert all(r["verified_unique"] for r in rows)
    monkeypatch.delenv(PROFILE.key_variable)
    monkeypatch.setattr(TrialModel, "campaign", None)
    assert campaign(folder, panels) == rows
    assert all(
        key.encode() not in f.read_bytes() and b"never persist" not in f.read_bytes()
        for f in folder.iterdir()
    )
    turns = folder / "turns-0.json"
    turns.write_bytes(turns.read_bytes().replace(b'"p3"', b'"p0"'))
    with pytest.raises(ValueError):
        campaign(folder, panels)


def test_no_external_payload_or_unauthorized_client(panels):
    with pytest.raises(ValueError, match="Approval"):
        TrialModel.campaign(panels, "0" * 64)
    with pytest.raises(ValueError, match="fixed"):
        disclosure(
            [
                Panel(
                    "operator",
                    {},
                    (Probe(frames=(("100", "99"),), published_ns="99", evidence_sha256="a" * 64),),
                )
            ]
        )

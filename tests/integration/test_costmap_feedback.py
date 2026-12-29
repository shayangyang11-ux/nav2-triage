"""No network. Check feedback disclosure and control matching as well as scoring."""

import json

import pytest

from evals.p3.design import search
from evals.p3.feedback.evidence import identifiers, observe, old_counts, seeds
from evals.p3.feedback.judge import compare, faults
from evals.p3.feedback.revise import body, campaign, disclosure
from evals.p3.program import READS, ROOT
from evals.p3.score import load_windows
from scripts.costmap_feedback import review


def test_published_campaign_without_credentials(monkeypatch, tmp_path):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    source = ROOT / "feedback/record"
    report = review(source, ROOT / "repeat", tmp_path / "review")
    assert report["calls"] == 8 and report["cost_microcny"] == 26394
    assert report["feedback_minus_retry"] == {"general": -1, "investigator": 0}
    assert report["rules"]["passed"]
    for label, policy in report["policies"].items():
        first, last = policy["attempts"]
        assert first["exact"] and first["changed"] and not last["changed"]
        assert len(first["identified"]) == (2 if label.startswith("general") else 4)
        assert last["score"]["criteria"]["accepts_fix"]
        assert policy["passed"] == (label == "general_retry")
    assert report["policies"]["general_retry"]["attempts"][1]["score"]["synthetic"] == {
        "extra_full": 0,
        "lost_resize": 5,
    }


def test_equal_inputs_except_attempted_observations():
    runs = seeds()["investigator"]
    observation = observe(runs, old_counts())
    assert observation == [{"initial": [1, 1, 0, 0]}, {"initial": [0, 0, 0, 0]}]
    retry, feedback = [json.loads(body("investigator", runs, x)) for x in (None, observation)]
    left, right = [json.loads(x["messages"][1].pop("content")) for x in (retry, feedback)]
    assert right.pop("measurements") == observation and left == right
    assert retry == feedback and left["source"] == {"endpoints": READS["endpoints"]}
    assert set(left) == {"source", "ticket", "prior", "channels"}


def test_planned_second_turn_is_observed_not_seed_or_solution(monkeypatch, tmp_path):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "dummy-key")
    sent = []
    candidate = search(READS)

    def mock(profile, key, raw, ms):
        data = json.loads(json.loads(raw)["messages"][1]["content"])
        sent.append(data)
        args = json.dumps(dict(suspect=[], runs=candidate))
        msg = dict(
            role="assistant",
            tool_calls=[dict(type="function", function=dict(name="decide", arguments=args))],
        )
        return json.dumps(
            dict(
                model=profile.model,
                choices=[dict(finish_reason="tool_calls", message=msg)],
                usage=dict(prompt_tokens=5, completion_tokens=3, total_tokens=8),
            )
        ).encode()

    folder = tmp_path / "batch"
    with pytest.raises(ValueError, match="Disclosure"):
        campaign(folder, "bad", mock)
    assert not sent
    histories = campaign(folder, disclosure()["approval"], mock)
    assert len(sent) == 8
    assert "measurements" not in sent[1] and sent[1]["prior"] == candidate
    assert sent[4]["measurements"] == observe(seeds()["investigator"], old_counts())
    assert sent[5]["measurements"] == observe(candidate, old_counts())
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    assert campaign(folder) == histories
    assert all(row["passed"] for row in compare(histories, ROOT / "repeat")["policies"].values())
    target = tmp_path / "review"
    result = review(folder, ROOT / "repeat", target)
    assert review(folder, ROOT / "repeat", target, True) == result
    assert result["feedback_minus_retry"] == {"general": 0, "investigator": 0}
    assert result["rules"]["synthetic"] == {"extra_full": 5, "lost_resize": 5}
    assert all(not r["attempts"][0]["exact"] for r in result["policies"].values())
    with pytest.raises(ValueError, match="Feedback capture"):
        compare(histories, ROOT / "k7")
    path = next(folder.glob("investigator_feedback_2-*.json"))
    row = json.loads(path.read_bytes())
    row["request"] = "0" * 64
    path.write_text(json.dumps(row))
    with pytest.raises(ValueError, match="Invalid or missing"):
        campaign(folder)


def test_do_not_label_correct_late_assertions_as_defective():
    _, windows = load_windows(ROOT / "repeat")
    prior = seeds()["investigator"]
    wrong = faults(prior, windows)
    assert len(wrong) == 4
    assert wrong == {name for name in identifiers(prior) if name.endswith("_update")}
    assert "r2.initial.expect_grid" not in wrong


def test_no_credit_for_deleting_checks_or_picking_the_best_round():
    from nav2_triage.application.stop_inquiry import digest

    initial = seeds()["general"]
    corrected = search(READS)
    weak = [["join", "publish", "expect_grid"]]

    def change(old, new):
        return dict(prior=digest(old), suspect=[], status="completed", usage=None, runs=new)

    turns = [change(initial, corrected), change(corrected, weak)]
    result = compare({"general_feedback": turns}, ROOT / "repeat")
    row = result["policies"]["general_feedback"]
    assert row["attempts"][0]["score"]["passed"]
    assert row["attempts"][1]["score"]["criteria"]["accepts_fix"]
    assert not row["passed"]
    assert result["feedback_minus_retry"]["general"] is None

"""Offline policy, budget and replay controls. No real model or ROS needed."""

import json

import pytest

from evals.deployment.cases import load
from evals.deployment.flash import campaign, disclosure
from evals.deployment.inquiry import Rules, investigate
from evals.deployment.score import compare, grade
from evals.deployment.view import render


def test_pinned_evidence_and_conditional_checks():
    sample, cases = load()
    assert cases[0].tools["motion"] == cases[3].tools["motion"]
    assert cases[2].tools["runtime"] == cases[3].tools["runtime"]
    assert cases[5].tools["timing"] == {"status": "unavailable"}
    data = compare(sample, cases)
    assert data["paired"] is None and "flash" not in data["policies"]
    fixed, enhanced = data["policies"].values()
    assert fixed["summary"]["checks"] == 18 and enhanced["summary"]["checks"] == 15
    assert enhanced["summary"]["passed"] == 6
    rows = enhanced["rows"]
    assert rows[4]["order"] == ["motion", "runtime", "source"]
    assert rows[5]["order"] == ["motion"]
    assert rows[3]["review"]["next_check"] == "bind_trace_and_runtime"
    assert all(len(row["order"]) == len(set(row["references"])) <= 3 for row in rows)


def test_guess_has_no_credit():
    _, cases = load()
    row = investigate(cases[0], Rules())
    row["observed"].pop("paired_test")
    scored = grade(row, 0)
    assert scored["matched"] and not scored["passed"] and scored["overclaim"]
    assert scored["review"]["state"] == "hold"


def test_unapproved_context_fails_before_transport(tmp_path):
    sample, cases = load()
    with pytest.raises(ValueError, match="Approval"):
        campaign(sample, cases, tmp_path / "live", "wrong")
    cases[0].tools["runtime"]["path"] = "private"
    with pytest.raises(ValueError, match="fixed six"):
        disclosure(sample, cases)


def test_full_offline_transport_replay_and_mixed_run(tmp_path, monkeypatch):
    sample, cases = load()
    preview = disclosure(sample, cases)
    assert preview["maximum_requests"] == 24 and preview["reserved_microcny"] == 245760
    assert all(len(possible) == 86 for possible in preview["requests"])
    key = "FAKE_UNIT_TEST_TOKEN"
    monkeypatch.setenv("DEEPSEEK_API_KEY", key)
    calls = []

    def transport(profile, secret, body, timeout):
        assert secret == key and key.encode() not in body
        assert not any(
            x in body
            for x in (b"recording_id", b"expected", b"sha256", b"5857", b"manifest", b"parent")
        )
        assert len(body) + 1024 <= 4096
        seen = json.loads(json.loads(body)["messages"][1]["content"])["observations"]
        calls.append(list(seen))
        if "motion" not in seen:
            value = "motion"
        elif "status" in seen["motion"]:
            value = "need_motion"
        elif "runtime" not in seen:
            value = "runtime"
        elif "status" in seen["runtime"]:
            value = "need_runtime"
        elif "source" not in seen:
            value = "source"
        else:
            value = {"true": "enabled", "false": "disabled", "undeclared": "legacy"}[
                seen["runtime"]["stamp_option"]
            ]
        tool = dict(
            type="function", function=dict(name="decide", arguments=json.dumps(dict(action=value)))
        )
        out = dict(
            model="deepseek-flash",
            choices=[
                dict(finish_reason="tool_calls", message=dict(role="assistant", tool_calls=[tool]))
            ],
            usage=dict(prompt_tokens=800, completion_tokens=40, total_tokens=840),
        )
        return json.dumps(out).encode()

    folder = tmp_path / "receipts"
    rows = campaign(sample, cases, folder, preview["approval"], transport)
    assert len(calls) == 21 and calls.count([]) == 6
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    assert campaign(sample, cases, folder) == rows
    report = compare(sample, cases, rows)
    assert report["paired"]["losses"] == 1
    assert report["paired"]["both_pass"] == 5
    flash = report["policies"]["flash"]
    assert flash["rows"][3]["claim"] == "enabled"
    assert flash["summary"]["blocked_overclaims"] == 1
    assert flash["summary"]["rules_on_selected"] == 6
    assert flash["summary"]["blocked_correct_mechanisms"] == 0
    assert "DeepSeek Flash" in render(report)
    receipt = folder / "1-2.json"
    data = json.loads(receipt.read_bytes())
    data["request"] = "0" * 64
    receipt.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="Unverified"):
        campaign(sample, cases, folder)

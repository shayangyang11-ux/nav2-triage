"""P2-D tests without a public checkout, network access or real credentials."""

import json
from urllib.request import Request

import pytest

from evals import nav2_agent as agent
from evals import smoother_archive as archive
from evals import smoother_review as review
from evals.nav2_search import Search
from scripts import review_tickets as cli


def frame(ns, x):
    return f"""header:
  stamp: {{sec: 1, nanosec: {ns}}}
twist:
  linear: {{x: {x}, y: 0, z: 0}}
  angular: {{x: 0, y: 0, z: 0}}
---
""".encode()


def items():
    searches = [
        Search(row["symptom"], {review.TARGET: "int velocity;\n" * 320, "other.cpp": "int x;"})
        for row in archive.inventory()
    ]
    return searches, tuple(s.pin for s in searches)


def test_catalog_and_frozen_budget():
    rows = archive.inventory()
    assert [r["revision"] for r in rows] == list(review.FIXES)
    assert all(len(r["files"]) == 7 and review.TARGET in r["files"] for r in rows)
    assert len({oid for r in rows for oid in r["files"].values()}) == 16
    searches, pins = items()
    preview = agent.disclosure(searches, pins=pins)
    assert preview["max_requests"] == 8 and preview["reserved_microcny"] == 360448
    for s in searches:
        for pair in (None, (0, 1)):
            raw = agent.body(s, pair)
            for issue, pr, fix, _, title in review.FIXES.values():
                assert all(str(v).encode() not in raw for v in (f"#{issue}", f"#{pr}", fix, title))
            assert archive.ATTACHMENT.encode() not in raw


def test_trace_keeps_file_order_and_separates_velocity_change():
    result = review.trace_review(frame(4, 1) + frame(4, 1) + frame(4, 2) + frame(3, 0))
    assert result["frames"] == 4 and result["distinct_stamps"] == 2
    assert result["repeated_at"] == [2, 3] and result["changed_at"] == [3]
    assert result["example"]["before"][0] == 1 and result["example"]["after"][0] == 2
    assert result["reversed_at"] == [4]


@pytest.mark.parametrize("bad", [frame(-1, 1), frame(10**9, 0), frame(4, ".nan"), b"---\n"])
def test_invalid_frames_never_join_neighbors(bad):
    with pytest.raises(ValueError):
        review.trace_review(frame(1, 2) + bad + frame(1, 2))


def test_wrong_attachment_and_redirect_are_rejected(tmp_path):
    (tmp_path / archive.TRACE).write_bytes(frame(7, 1))
    with pytest.raises(ValueError, match="attachment"):
        archive.attachment(tmp_path)
    with pytest.raises(ValueError, match="redirect"):
        archive.AttachmentRedirect().redirect_request(
            Request(archive.ATTACHMENT), None, 302, "", {}, "https://example.org/elsewhere"
        )


def test_offline_replay_and_scoring_boundary(monkeypatch, tmp_path):
    monkeypatch.setattr(archive, "load", lambda _: items())
    monkeypatch.setattr(archive, "attachment", lambda _: frame(4, 1) + frame(4, 2))
    monkeypatch.delenv(agent.PROFILE.key_variable, raising=False)
    folder = tmp_path / "out"
    result = cli.compare(None, folder)
    assert "agent" not in result["source"]["summary"]
    assert len(result["source"]["cases"]) == 4
    reverse = next(c for c in result["source"]["cases"] if c["issue"] == 3526)
    assert reverse["anchors"] == [205, 206]
    assert result["root_cause_error_rate"] is None and result["root_cause_eligible"] == 0
    assert result["excluded"][0]["issue"] == 4863
    page = (folder / "index.html").read_text("utf8")
    assert "nav2_collision_monitor/" not in page and review.TARGET in page
    cli.compare(None, folder, verify=True)
    (folder / "tickets.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="mismatch"):
        cli.compare(None, folder, verify=True)


def test_approval_does_not_transfer_between_campaigns(tmp_path, monkeypatch):
    searches, pins = items()
    monkeypatch.setattr(archive, "load", lambda _: (searches, pins))
    folder = tmp_path / "model"
    old = agent.disclosure(searches[:3])["approval"]
    with pytest.raises(ValueError, match="Approval"):
        agent.smoother_campaign(None, folder, approval=old)
    monkeypatch.setenv(agent.PROFILE.key_variable, "offline-placeholder")
    calls = []

    def fake(profile, key, raw, timeout):
        calls.append(raw)
        view = json.loads(json.loads(raw)["messages"][1]["content"])
        action = (
            dict(first=0, second=1)
            if "index" in view
            else dict(file=0, line=1, mechanism="review", probe="measure")
        )
        call = dict(type="function", function=dict(name="decide", arguments=json.dumps(action)))
        usage = dict(prompt_tokens=50, completion_tokens=15, total_tokens=65)
        msg = dict(role="assistant", tool_calls=[call])
        return json.dumps(
            dict(
                model=profile.model,
                usage=usage,
                choices=[dict(finish_reason="tool_calls", message=msg)],
            )
        ).encode()

    approval = agent.disclosure(searches, pins=pins)["approval"]
    turns = agent.smoother_campaign(None, folder, approval=approval, transport=fake)
    assert len(turns) == len(calls) == 8
    monkeypatch.delenv(agent.PROFILE.key_variable)
    assert agent.smoother_campaign(None, folder) == turns

"""No real network or credentials in CI. Public corpus is only used by CLI replays."""

import json
from types import SimpleNamespace

import pytest

from evals import nav2_agent as agent
from evals.nav2_archive import check, inventory
from evals.nav2_probes import height, rotation, threshold
from evals.nav2_review import KEY, score
from evals.nav2_search import INCIDENTS, Search
from evals.nav2_view import section


def test_pinned_sources_and_counterexamples():
    revisions = inventory()
    assert revisions.keys() == KEY.keys() == INCIDENTS.keys()
    assert len({h for files in revisions.values() for h in files.values()}) == 56
    for rev, (_, target, *_) in KEY.items():
        assert target in revisions[rev]
        assert not any("test/" in file for file in revisions[rev])
    with pytest.raises(ValueError):
        check(b"altered", "0" * 40)
    assert [p["planar_only"] for p in rotation()] == [False, True]
    assert [p["including_yaw"] for p in rotation()] == [True, True]
    assert all(p["strict"] == p["legacy_override_inclusive"] for p in threshold())
    assert [p["raw_in_band"] for p in height()] == [True, False]
    assert all(p["base_z_mm"] == p["mount_mm"] + p["raw_z_mm"] == 600 for p in height())


def fixture():
    rev = next(iter(INCIDENTS))
    target = KEY[rev][1]
    search = Search(
        "angular velocity",
        {
            target: "// comment\n" + "int velocity = 1;\n" * 33,
            "src/a.cpp": "struct Sample {};\n",
            "src/b.cpp": "int other;\n",
        },
    )
    return rev, search


def test_reject_unseen_and_ambiguous_evidence():
    _, s = fixture()
    assert s.inspect((1, 0)) == s.inspect((0, 1))
    for pair in [(0, 0), (0, -1), (True, 0)]:
        with pytest.raises(ValueError):
            s.inspect(pair)
    for file, line in [(2, 1), (0, 1), (1, 2)]:
        with pytest.raises(ValueError):
            agent.validate(
                s, (0, 1), agent.Location(file=file, line=line, mechanism="a", probe="b")
            )


def test_separate_patch_scoring_and_untrusted_text():
    rev, s = fixture()
    pair = SimpleNamespace(action=agent.Pair(first=0, second=1), status="ok")

    def at(n):
        action = agent.Location(file=0, line=n, mechanism="<script>", probe="a")
        return score(s, rev, [pair, SimpleNamespace(action=action, status="ok")])

    case = at(32)
    assert case["methods"]["agent"]["nearby"] and not case["methods"]["agent"]["exact"]
    assert at(30)["methods"]["agent"]["exact"]
    assert not at(2)["methods"]["agent"]["nearby"]
    assert "&lt;script&gt;" in section(case)
    assert KEY[rev][0].encode() not in agent.body(s, (1, 0))


@pytest.mark.parametrize("missing", [True, False])
def test_two_stage_budget_and_replay(tmp_path, monkeypatch, missing):
    _, s = fixture()
    monkeypatch.setattr(agent, "load", lambda _: [s] * 3)
    monkeypatch.setenv(agent.PROFILE.key_variable, "offline-placeholder")
    calls = []

    def transport(profile, key, body, timeout):
        view = json.loads(json.loads(body)["messages"][1]["content"])
        calls.append(view)
        if "index" in view:
            assert set(view) == {"index", "symptom"}
            action = dict(first=1, second=0)
        else:
            assert set(view) == {"files", "symptom"}
            assert len(view["files"]) == 2 and b"other" not in body
            action = dict(file=0, line=30, mechanism="review", probe="measure")
        call = dict(type="function", function=dict(name="decide", arguments=json.dumps(action)))
        message = dict(role="assistant", tool_calls=[call])
        usage = dict(prompt_tokens=50, completion_tokens=15, total_tokens=65)
        return json.dumps(
            dict(
                model=profile.model,
                choices=[dict(finish_reason="tool_calls", message=message)],
                usage=None if missing else usage,
            )
        ).encode()

    approval = agent.disclosure([s] * 3)["approval"]
    path = tmp_path / "evidence"
    with pytest.raises(ValueError, match="Approval"):
        agent.campaign(None, path, approval="wrong", transport=transport)
    turns = agent.campaign(None, path, approval=approval, transport=transport)
    assert len(calls) == len(turns) == (1 if missing else 6)
    with pytest.raises(FileExistsError):
        agent.campaign(None, path, approval=approval, transport=transport)
    monkeypatch.delenv(agent.PROFILE.key_variable)
    assert agent.campaign(None, path) == turns
    (path / "receipt.json").write_bytes(b"[]")
    with pytest.raises(ValueError, match="Evidence mismatch"):
        agent.campaign(None, path)

"""Host-verified discovery with no network or native build required."""

import json
import shutil
from hashlib import sha256

import pytest

from evals.limiter.inputs import DOMAINS, ROOT, enhanced, validate
from evals.limiter.planner import campaign, disclosure
from evals.limiter.score import load, proposal, trigger
from scripts.limiter_discovery import compare


def test_dispatch_limits_and_replay(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-only-fake")
    folder = tmp_path / "turns"
    calls = []

    def mock(profile, key, body, timeout):
        data = json.loads(body)
        item = json.loads(data["messages"][1]["content"])
        assert set(item) == {"ticket", "columns", "source"}
        assert set(item["source"]) <= {"implementation", "tests"}
        assert not any(s in body for s in (b"after", b"pull/", b"archive", b"test-only-fake"))
        calls.append(body)
        case = "axis" if len(item["columns"]) == 6 else "ramp"
        step = len(item["source"])
        decision = dict(action=["implementation", "tests", "submit"][step])
        if step == 2:
            decision["runs"] = [[-1, 0, 1, 2, 0, 0]] if case == "axis" else [[-2, 0, 1, 1]]
        tool = dict(type="function", function=dict(name="decide", arguments=json.dumps(decision)))
        return json.dumps(
            dict(
                model=profile.model,
                choices=[
                    dict(
                        finish_reason="tool_calls",
                        message=dict(role="assistant", tool_calls=[tool]),
                    )
                ],
                usage=dict(prompt_tokens=100, completion_tokens=20, total_tokens=120),
            )
        ).encode()

    manifest = disclosure()
    with pytest.raises(ValueError, match="Disclosure"):
        campaign(folder, "wrong", mock)
    rows = campaign(folder, manifest["approval"], mock)
    assert rows.keys() == DOMAINS.keys()
    assert all(r["status"] == "completed" for r in rows.values())
    assert rows == campaign(folder, transport=mock)
    result = compare(tmp_path / "mock", folder)
    assert result["cases"]["axis"]["exclusive"] == {
        "agent": ["inherited"],
        "enhanced": ["explicit"],
    }
    assert result["cases"]["ramp"]["exclusive"] == {"agent": ["cross"], "enhanced": ["hold"]}
    for case in result["cases"].values():
        paired = case["paired"]
        assert set(paired["hybrid"]) == set(case["triggers"])
        assert sum(paired["outcomes"].values()) == 128
        assert paired["outcomes"]["gain"] > 0
    assert b"AgentCross" in (tmp_path / "mock/ramp.cpp").read_bytes()
    assert len(calls) == manifest["maximum_requests"] == 6
    with pytest.raises(FileExistsError):
        campaign(folder, manifest["approval"], mock)
    path = folder / "axis-1.json"
    data = json.loads(path.read_bytes())
    data["decision"]["action"] = "tests"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="Unverified"):
        campaign(folder, transport=mock)
    assert len(calls) == 6


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [[1, 0, 0, 1]] * 2,
        [[False, 0, 0, 1]],
        [[1, 0, 0, 5]],
        [[0, 0, 0]],
        [[v, 0, 0, 1] for v in range(5)],
    ],
)
def test_bounded_inputs(rows):
    with pytest.raises(ValueError):
        validate("ramp", rows)


def test_compiled_results_and_no_model_claim(tmp_path):
    output = tmp_path / "review"
    report = compare(output)
    assert report["plans"] is None
    axis = report["cases"]["axis"]
    ramp = report["cases"]["ramp"]
    assert axis["exclusive"] is None
    assert axis["triggers"] == {"explicit": 1248, "inherited": 312}
    assert ramp["triggers"] == {"hold": 288, "cross": 272}
    assert axis["strategies"]["enhanced"]["first"] == {"explicit": 1}
    assert ramp["strategies"]["enhanced"]["first"] == {"hold": 4}
    assert axis["rule_seeds"]["any"] == 33
    assert ramp["rule_seeds"]["any"] == 92
    assert axis["paired"]["rules_any"] == 64
    assert ramp["paired"]["rules_any"] == 125
    for case, row in report["cases"].items():
        paired = row["paired"]
        assert paired["outcomes"] is None and paired["hybrid"] is None
        first = enhanced(case)
        rows = first + [t["row"] for t in paired["continuation"]]
        assert rows == enhanced(case, budget=8)
        assert len(set(map(tuple, rows))) == 8
        with pytest.raises(ValueError, match="budget"):
            validate(case, rows)
        assert all(row["tests"]["before"]["before"].values())
        assert not all(row["tests"]["before"]["after"].values())
        assert (output / f"{case}.cpp").read_bytes().count(b"TEST(") == 3
    assert sum(ramp["tests"]["after"]["before"].values()) == 3
    (output / "axis.cpp").write_bytes(b"")
    with pytest.raises(ValueError, match="Evidence mismatch"):
        compare(output, verify=True)


def test_rejects_uncontrolled_differences_and_corrupt_archive(tmp_path):
    assert trigger("ramp", (-2, 0, 2, 4), ((2, 0.5), (2, 0.25))) is None
    assert trigger("ramp", (-2, 0, 1, 1), ((1.875, 2), (1, 0.0625))) is None
    assert trigger("axis", (-1, 0, 1, 2, 0, 0), ((-0.5, -0.75), (-0.75, -0.75))) == "inherited"
    assert trigger("axis", (-1, 0, 1, 2, 0, 0), ((-0.5, -0.75), (-0.5, -0.5))) is None
    folder = shutil.copytree(ROOT / "archive", tmp_path / "copy")
    shutil.copyfile(folder / "axis-before.gz", folder / "axis-after.gz")
    with pytest.raises(ValueError, match="Invalid measurements"):
        load(folder)


def test_real_batch_distinguishes_missing_submission_from_miss(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    folder = ROOT / "record"
    digest = sha256(b"".join(p.read_bytes() for p in sorted(folder.iterdir())))
    assert digest.hexdigest() == "93fc7450e51bf5c0cfdf63b56f673a784948fa1c1ff138274287613172efe620"
    output = tmp_path / "review"
    report = compare(output, folder)
    plans = report["plans"]
    assert sum(p["usage"]["cost_microcny"] for p in plans.values()) == 12888
    assert sum(p["calls"] for p in plans.values()) == 6
    axis, ramp = report["cases"].values()
    assert axis["strategies"]["agent"] == dict(first={}, trials=[], unavailable="step_limit")
    assert ramp["strategies"]["agent"]["first"] == {}
    assert [v["row"] for v in ramp["strategies"]["agent"]["trials"]] == [
        [4, 3, 4, j] for j in range(1, 5)
    ]
    assert axis["paired"]["outcomes"] == dict(gain=0, same=95, loss=33, tradeoff=0)
    assert ramp["paired"]["outcomes"] == dict(gain=0, same=66, loss=62, tradeoff=0)
    for case in plans:
        assert b"Agent" not in (output / f"{case}.cpp").read_bytes()
    with pytest.raises(ValueError, match="Unverified"):
        proposal("axis", dict(plans["axis"], reason="provider_timeout"), {})


def test_resume_only_dispatches_new_cases(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-only-fake")
    source = ROOT / "record"
    batch = tmp_path / "batch"
    batch.mkdir()
    for name in ("approval.txt", "axis-1.json", "axis-2.json"):
        shutil.copyfile(source / name, batch / name)
    approval = disclosure()["approval"]
    sent = []

    def fake(profile, key, body, timeout):
        sent.append(body)
        assert b"limit_second_derivative" in body
        decision = json.loads((source / f"ramp-{len(sent)}.json").read_bytes())["decision"]
        call = dict(type="function", function=dict(name="decide", arguments=json.dumps(decision)))
        return json.dumps(
            dict(
                model=profile.model,
                choices=[
                    dict(
                        finish_reason="tool_calls",
                        message=dict(role="assistant", tool_calls=[call]),
                    )
                ],
                usage=dict(prompt_tokens=100, completion_tokens=20, total_tokens=120),
            )
        ).encode()

    with pytest.raises(ValueError, match="Unverified"):
        campaign(batch, approval, fake, resume=True)
    assert not sent
    shutil.copyfile(source / "axis-3.json", batch / "axis-3.json")
    rows = campaign(batch, approval, fake, resume=True)
    assert rows["axis"]["reason"] == "step_limit" and rows["ramp"]["status"] == "completed"
    assert rows == campaign(batch, approval, fake, resume=True)
    assert len(sent) == 3

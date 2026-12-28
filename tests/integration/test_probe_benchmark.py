"""Two probes, one grounded report, and no network dependency."""

import json
from functools import partial

import pytest

from evals.probe_benchmark import Bench, result
from evals.probe_fixtures import CASES, fixture_pin
from evals.probe_protocol import PIN, PROFILES, ProbeCloud, approval
from nav2_triage.adapters.experiments.local import LocalTiming
from nav2_triage.adapters.experiments.timing_worker import compute
from nav2_triage.application.experiments.contracts import TimingResult
from scripts import compare_probes as cli


class Kernel:
    def __init__(self):
        self.engine = LocalTiming().engine

    def execute(self, data, cancelled, *, expected):
        assert not cancelled() and expected == self.engine()
        return TimingResult.model_validate(compute(data.model_dump()))


def fake_response(profile, action, usage=True):
    call = dict(type="function", function=dict(name="decide", arguments=json.dumps(action)))
    message = dict(role="assistant", tool_calls=[call], content="do not persist")
    return json.dumps(
        dict(
            model=profile.model,
            choices=[dict(finish_reason="tool_calls", message=message)],
            usage=dict(prompt_tokens=80, completion_tokens=20, total_tokens=100) if usage else None,
        )
    ).encode()


def reply(view):
    actions = ["batch", "retry", "report"]
    final = view["turn"] == 3
    return dict(
        action=actions[view["turn"] - 1], hypothesis="no_flip", line=0, refs=[1, 2] if final else []
    )


@pytest.mark.parametrize("provider", ["qwen", "deepseek"])
def test_blind_twins_baselines_and_offline_replay(monkeypatch, tmp_path, provider):
    assert fixture_pin() == PIN
    key = "local-dummy-key"
    monkeypatch.setenv(PROFILES[provider].key_variable, key)
    monkeypatch.setattr(cli, "LocalTiming", Kernel)
    bodies = []

    def send(profile, token, body, timeout):
        assert token == key and timeout > 0
        bodies.append(body)
        data = json.loads(body)
        view = json.loads(data["messages"][1]["content"])
        assert set(view) == {
            "source",
            "now",
            "timeout",
            "fields",
            "samples",
            "turn",
            "measurements_ref_sample_published",
            "previous_predictions",
        }
        assert key.encode() not in body and all(c.key.encode() not in body for c in CASES)
        assert len(body) <= 3072 and data["max_tokens"] == 256
        return fake_response(profile, reply(view))

    monkeypatch.setattr(cli, "ProbeCloud", partial(ProbeCloud, transport=send))
    folder = tmp_path / "result"
    report = cli.run(folder, live=[(provider, approval(provider))])
    assert len(bodies) == 12 and bodies[3] == bodies[6] and bodies[4] != bodies[7]
    assert max(p["coverage"] for p in report["fixed_pairs"]) == 2
    assert report["deterministic_first_ceiling"] == 2
    plans = report["strategies"]
    assert plans["fixed"]["summary"]["diagnosis"] == 3
    assert plans["ast"]["summary"]["located"] == 3
    assert plans["ast"]["summary"]["diagnosis"] == 4
    # A model claiming nothing happened despite a measured flip is rejected.
    assert [r["decision"] for r in plans[provider]["rows"]] == ["no_flip", None, None, "no_flip"]
    assert plans[provider]["summary"]["estimated_microcny"] == 3840
    assert all(
        b"do not persist" not in p.read_bytes() and key.encode() not in p.read_bytes()
        for p in folder.iterdir()
    )
    monkeypatch.delenv(PROFILES[provider].key_variable)
    monkeypatch.setattr(cli, "ProbeCloud", None)
    assert cli.run(folder, verify=True) == report
    path = folder / f"{provider}-1.json"
    path.write_bytes(path.read_bytes().replace(b'"batch"', b'"edge"'))
    with pytest.raises(ValueError):
        cli.run(folder, verify=True)


def test_stop_on_unknown_metering(monkeypatch, tmp_path):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "local-dummy-key")
    monkeypatch.setattr(cli, "LocalTiming", Kernel)

    def send(profile, token, body, timeout):
        return fake_response(profile, reply({"turn": 1}), usage=False)

    monkeypatch.setattr(cli, "ProbeCloud", partial(ProbeCloud, transport=send))
    folder = tmp_path / "result"
    report = cli.run(folder, live=[("deepseek", approval("deepseek"))])
    stats = report["strategies"]["deepseek"]["summary"]
    assert stats["turns"] == stats["unmetered"] == 1
    assert cli.run(folder, verify=True) == report


@pytest.mark.parametrize(
    "refs,hypothesis,line,expected",
    [
        ([1, 2], "false_stop", 6, "false_stop"),
        ([1, 2], "missed_stop", 6, None),
        ([1, 1], "false_stop", 6, None),
        ([1, 2], "false_stop", 4, "false_stop"),
    ],
)
def test_measurement_gate_and_separate_line_score(monkeypatch, refs, hypothesis, line, expected):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "local-dummy-key")

    def send(profile, token, body, timeout):
        view = json.loads(json.loads(body)["messages"][1]["content"])
        data = reply(view)
        if view["turn"] == 1:
            data["action"] = "edge"
        if view["turn"] == 3:
            data.update(refs=refs, hypothesis=hypothesis, line=line)
        return fake_response(profile, data)

    model = ProbeCloud("deepseek", 0, approval("deepseek"), send)
    row = result(Bench(Kernel()), 0, model)
    assert row["decision"] == expected
    assert row["line_match"] == bool(expected and line == 6)


def test_invalid_approval_prevents_run(tmp_path):
    with pytest.raises(ValueError, match="approval"):
        cli.run(tmp_path / "result", live=[("deepseek", "bad")])
    with pytest.raises(ValueError, match="offline"):
        cli.run(tmp_path / "result", verify=True, live=[("deepseek", approval("deepseek"))])
    assert not (tmp_path / "result").exists()

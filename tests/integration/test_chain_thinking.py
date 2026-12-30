"""The paid path is exercised with a fake transport. Never dispatch in CI."""

import json
from hashlib import sha256
from pathlib import Path

import pytest

from evals.chain.thinking import cases, disclosure, normalize, payload, replay, run_live, schedule
from evals.chain.thinking_report import compare, measure, render
from nav2_triage.harness.protocol import ProviderFailure


def response(content, *, thinking=True, finish="stop"):
    return json.dumps(
        dict(
            model="deepseek-flash",
            usage=dict(
                prompt_tokens=500,
                completion_tokens=30,
                total_tokens=530,
                completion_tokens_details={"reasoning_tokens": 10 if thinking else 0},
            ),
            choices=[
                dict(
                    finish_reason=finish,
                    message=dict(
                        content=content,
                        reasoning_content="private-provider-field" if thinking else None,
                    ),
                )
            ],
        )
    ).encode()


def test_modes_offer_same_anonymous_material():
    assert len(cases()) == 9
    assert len(list(schedule("paired"))) == 18
    assert disclosure("paired")["reserved_microcny"] == 368640
    assert [(k, m) for k, m, _ in schedule("single")] == [("mixed", "enabled")]
    for _, snapshot in cases().values():
        on, off = [json.loads(payload(snapshot, m)) for m in ("enabled", "disabled")]
        assert on.pop("thinking") == {"type": "enabled"}
        assert off.pop("thinking") == {"type": "disabled"}
        assert on.pop("reasoning_effort") == "high"
        assert on == off and "temperature" not in on
        assert on["model"] == "deepseek-flash"
        ticket = json.loads(on["messages"][1]["content"])
        assert set(ticket) == {"labels", "observations"}
        assert not any(
            name in str(ticket)
            for name in (
                "expected",
                "capture",
                "binary",
                "origin",
                "runner",
                "mixed",
                "c0",
                "approval",
            )
        )


def test_single_and_paired_replay(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-secret")
    sent = []

    def transport(profile, key, raw, timeout):
        assert profile.endpoint == "https://api.deepseek.com/chat/completions"
        sent.append(raw)
        return response(
            json.dumps({"claim": "conflict", "evidence": ["traffic", "driver"]}),
            thinking=json.loads(raw)["thinking"]["type"] == "enabled",
        )

    folder = tmp_path / "batch"
    with pytest.raises(ValueError, match="Disclosure"):
        run_live(folder, "paired", disclosure("single")["approval"], transport)
    for scope, n in (("single", 1), ("paired", 18)):
        sent.clear()
        root = folder / scope
        approval = disclosure(scope)["approval"]
        run_live(root, scope, approval, transport)
        with pytest.raises(FileExistsError):
            run_live(root, scope, approval, transport)
        result = compare(root, scope)
        assert result["rows"]["enabled"]["mixed"]["passed"]
        assert (
            result["summary"]["enabled"]["reasoning_observed"]
            == result["summary"]["enabled"]["total"]
        )
        if scope == "paired":
            assert result["summary"]["disabled"]["reasoning_observed"] == 0
            assert result["summary"]["rules"]["passed"] == 9
        for data in (
            render(result),
            json.dumps(result).encode(),
            *(p.read_bytes() for p in root.iterdir()),
        ):
            assert b"private-provider-field" not in data and b"test-secret" not in data
        assert len(sent) == n
        path = root / "mixed-enabled.json"
        obj = json.loads(path.read_bytes())
        obj["request"] = "0" * 64
        path.write_bytes((json.dumps(obj, separators=(",", ":")) + "\n").encode())
        with pytest.raises(ValueError, match="mismatch"):
            replay(root, scope)


@pytest.mark.parametrize(
    ("content", "finish", "status"),
    [
        ("   ", "stop", "invalid"),
        ("partial", "length", "truncated"),
        ('{"claim":"delivered","claim":"silent","evidence":["traffic"]}', "stop", "invalid"),
        ('{"claim":"silent","evidence":["traffic","traffic"]}', "stop", "invalid"),
        ('{"claim":"silent","evidence":["secret"]}', "stop", "invalid"),
        ('{"claim":"silent","evidence":["traffic"],"text":"secret"}', "stop", "invalid"),
    ],
)
def test_invalid_output_not_forwarded(content, finish, status):
    turn = normalize(response(content, finish=finish), "0" * 64, 2)
    assert turn.status == status and turn.answer is None and turn.output_tokens == 30


def test_stop_on_unsettled_request(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-secret")
    sent = []

    def fail(*args):
        sent.append(True)
        raise ProviderFailure("provider_timeout")

    with pytest.raises(RuntimeError, match="without retry"):
        run_live(tmp_path / "batch", "paired", disclosure("paired")["approval"], fail)
    assert len(sent) == 1
    assert (tmp_path / "batch/a0-enabled.json").stat().st_size == 0


def test_correct_label_without_receipts_gets_no_credit():
    arm, snapshot = cases()["c0"]
    text = json.dumps(dict(claim="output_type", evidence=["traffic"]))
    row = measure(snapshot, arm, normalize(response(text), "0" * 64, 1))
    assert row["correct"] and not row["passed"] and row["overclaim"]
    assert row["missing"] == ["driver", "smoother"]
    assert row["reviewed"] == "unresolved"
    failed = measure(snapshot, arm, normalize(response("", finish="length"), "0" * 64, 1))
    assert failed["status"] == "truncated" and failed["claim"] is None


def test_real_flash_batch_replays_without_credentials(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    folder = Path(__file__).resolve().parents[2] / "evals/chain/paired"
    assert (
        sha256(b"".join(p.read_bytes() for p in sorted(folder.iterdir()))).hexdigest()
        == "cc809af127d08a565b8b1003dc505af2b6f62bd12b0c4e5d8a81820e8f892bd2"
    )
    report = compare(folder, "paired")
    assert report["pairs"] == dict(
        enabled_only=["b0", "f0"],
        disabled_only=["c0", "missing", "mixed"],
        both_delivered=["a0", "b0", "d0", "f0", "g0"],
    )
    summary = report["summary"]
    on, off = summary["enabled"], summary["disabled"]
    assert len(report["calls"]) == 18
    assert (on["correct"], off["correct"]) == (4, 4)
    assert (on["passed"], off["passed"], summary["rules"]["passed"]) == (3, 4, 9)
    assert (on["reasoning_observed"], off["reasoning_observed"]) == (9, 0)
    assert (on["reasoning_tokens"], off["reasoning_tokens"]) == (13050, 0)
    assert (on["truncated"], off["truncated"]) == (4, 0)
    assert on["cost_microcny"] + off["cost_microcny"] == 120670
    assert report["rows"]["enabled"]["d0"]["missing"] == ["controller", "smoother"]
    assert b"0.120670" in render(report)

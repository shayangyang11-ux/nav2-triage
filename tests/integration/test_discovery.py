"""Counterexamples, source anchoring, offline isolation and arithmetic boundaries."""

import json
import shutil
from dataclasses import replace
from hashlib import sha256

import pytest

from evals.discovery_cases import examples
from evals.discovery_model import PROFILE, campaign, disclosure
from evals.discovery_review import differences, evaluate, impact, packet, review
from evals.discovery_rules import Proposal, static_proposal
from nav2_triage.adapters.storage.git_project import LocalGit
from nav2_triage.diagnostics.stamp_expression import Expression
from scripts.discover_stamps import compare
from scripts.make_project_example import create


def test_hidden_contradiction_cannot_enter_the_request():
    cases = examples()
    assert cases[1].visible() == cases[4].visible()
    assert packet(cases[1]) == packet(cases[4])
    assert cases[1].identity() != cases[4].identity()
    result = evaluate(cases)
    assert result["summary"]["static"] == dict(novel=3, located=3, compatible=1, refuted=1)
    for c in result["cases"][:3]:
        assert len(c["known"]["first_counterexamples"]) == 7
        assert c["methods"]["static"]["distinct_reserved"] == 5
    assert result["cases"][3]["known"]["remaining_all"] == ["preserve"]
    assert result["cases"][4]["methods"]["static"]["mismatches"] == [4, 5]
    assert not result["deployment_authorized"]


def test_duplicate_inputs_and_wrong_locations_cannot_supply_evidence():
    case = examples()[0]
    proposed = static_proposal(case.files, case.paths)
    repeated = replace(case, probes=case.probes[:3] + case.probes[:2])
    assert review(repeated, proposed, differences(repeated))["status"] == "insufficient"

    def check(line):
        return review(
            case,
            Proposal(expression=proposed.expression, file="entry", line=line),
            differences(case),
        )

    assert check(1)["status"] == "unbound_line"
    assert check(5)["location_match"] is False


@pytest.mark.parametrize(
    "text",
    [
        "open(stamp)",
        "stamp.real",
        "__import__('os')",
        "max(stamp, 1, 2)",
        "stamp ** 500",
        "stamp if stamp > 1 else unsafe()",
        "stamp//0",
        "arrival+1",
        "stamp*9223372036854775807",
        "1+" * 90 + "2",
    ],
)
def test_formula_rejects_unbounded_or_untrusted_expressions(text):
    with pytest.raises(ValueError):
        Expression.parse(text).predict(examples()[0].probes[0].frames)


def test_timeout_interval_strictness():
    case = examples()[1]
    assert impact(case.probes[0], 500000000) is None
    assert impact(case.probes[5], 500000000) == dict(
        start_ns="6210000000", end_ns="6630000000", direction="later"
    )
    assert impact(examples()[0].probes[0], 500000000)["start_ns"] == "1965000001"


def test_project_entry_import_and_opaque_proposal(tmp_path):
    if not shutil.which("git"):
        pytest.skip("Local Git required")
    repo = tmp_path / "robot"
    create(repo)
    entry = "src/scan_adapter.py"
    rev = LocalGit().snapshot(repo, "fixed", (entry,))
    options = dict(repository=repo, observations=tmp_path / "paired.json")
    capture = dict(
        schema_version="stamp-observations/v1",
        entry=entry,
        commit=rev.commit,
        entry_sha256=sha256(rev.files[entry]).hexdigest(),
        topic="/scan",
        reset_each_run=True,
        same_clock=True,
        probes=[p.model_dump() for p in examples()[3].probes],
    )
    options["observations"].write_text(json.dumps(capture), encoding="utf8")
    brief = compare(tmp_path / "brief", **options, prepare=True)
    assert len(brief["observations"]) == 3 and "commit" not in brief
    assert "3691000000" not in json.dumps(brief)
    response = tmp_path / "response.json"
    proposal = dict(
        schema_version="stamp-proposal/v1",
        request_sha256=brief["request_sha256"],
        proposal=dict(file="entry", line=6, expression="stamp"),
    )
    response.write_text(json.dumps(proposal), encoding="utf8")
    output = tmp_path / "final"
    report = compare(output, **options, proposal=response)
    assert report["summary"]["imported"]["compatible"] == 1
    assert report == compare(output, **options, proposal=response, verify=True)
    assert "class ScanAdapter" not in (output / "index.html").read_text(encoding="utf8")
    with pytest.raises(ValueError):
        compare(output, **options, record=tmp_path)
    proposal["request_sha256"] = "0" * 64
    response.write_text(json.dumps(proposal), encoding="utf8")
    with pytest.raises(ValueError, match="bound"):
        compare(output, **options, proposal=response, verify=True)


def test_model_budget_and_replay_without_keys(tmp_path, monkeypatch):
    key = "offline-dummy-key"
    monkeypatch.setenv(PROFILE.key_variable, key)
    bodies = []

    def fake(profile, token, body, timeout):
        assert token == key and timeout == 30000
        assert key.encode() not in body and len(body) <= 3072
        data = json.loads(body)
        view = json.loads(data["messages"][1]["content"])
        assert set(view) == {"observations", "files"} and len(view["observations"]) == 3
        bodies.append(body)
        call = dict(
            type="function",
            function=dict(
                name="decide", arguments=json.dumps(dict(expression="stamp", file="entry", line=5))
            ),
        )
        message = dict(role="assistant", content="never store this", tool_calls=[call])
        return json.dumps(
            dict(
                model=profile.model,
                choices=[dict(finish_reason="tool_calls", message=message)],
                usage=dict(prompt_tokens=200, completion_tokens=30, total_tokens=230),
            )
        ).encode()

    folder = tmp_path / "fake"
    approval = disclosure()["approval"]
    with pytest.raises(ValueError):
        campaign(folder, approval="bad", transport=fake)
    turns = campaign(folder, approval=approval, transport=fake)
    assert len(bodies) == 5 and bodies[1] == bodies[4]
    with pytest.raises(FileExistsError):
        campaign(folder, approval=approval, transport=fake)
    monkeypatch.delenv(PROFILE.key_variable)
    assert campaign(folder) == turns
    assert all(
        b"never store" not in f.read_bytes() and key.encode() not in f.read_bytes()
        for f in folder.iterdir()
    )
    path = folder / "turn-0.json"
    path.write_bytes(path.read_bytes().replace(b'"stamp"', b'"first"'))
    with pytest.raises(ValueError):
        campaign(folder)

"""An exported trace must retain its request/receipt pairs and publication boundary."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from nav2_triage.application.investigate import Investigation

SAMPLE = Path(__file__).resolve().parents[2] / "examples/incidents/stale.investigation.json"


def test_static_trace_round_trip():
    src = SAMPLE.read_text(encoding="utf-8")
    assert Investigation.model_validate_json(src).model_dump(mode="json") == json.loads(src)


@pytest.mark.parametrize(
    "mutation",
    [
        "input",
        "seq",
        "offer",
        "context",
        "usage",
        "attempt",
        "receipt",
        "receipt_value",
        "ref",
        "missing",
        "publish",
        "terminal",
        "action",
        "counts",
        "late",
    ],
)
def test_reject_inconsistent_report(mutation):
    report = json.loads(SAMPLE.read_text(encoding="utf-8"))
    trace = report["trace"]
    events = trace["events"]
    first = trace["receipts"][0]
    if mutation == "input":
        report["input_sha256"] = "0" * 64
    elif mutation == "seq":
        events[1]["seq"] = 99
    elif mutation == "offer":
        events[1]["offered"] = []
    elif mutation == "context":
        events[1]["context_sha256"] = "a" * 64
    elif mutation == "usage":
        trace["metrics"]["usage"]["input_tokens"] += 1
    elif mutation == "attempt":
        events[2]["attempt"] = 2
    elif mutation == "receipt":
        first["query_sha256"] = "b" * 64
    elif mutation == "receipt_value":
        first["result"]["facts"][0]["value"] = "changed"
    elif mutation == "ref":
        trace["accepted"]["citations"][-1]["evidence_ids"][0] = "d" * 64
    elif mutation == "missing":
        trace["receipts"].pop()
    elif mutation == "publish":
        report["decision"] = None
    elif mutation == "terminal":
        trace["status"] = "failed"
    elif mutation == "action":
        trace["accepted"]["verdict"] = "expected_stop"
    elif mutation == "counts":
        trace["metrics"]["executions"] -= 1
    else:
        events.append(events[-1] | {"seq": len(events) + 1})
    with pytest.raises(ValidationError):
        Investigation.model_validate_json(json.dumps(report))

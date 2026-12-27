"""The offline artifact, public JSON and rule-backed references share one contract."""

import base64
import hashlib
import json
import re
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.investigate import Investigator
from nav2_triage.application.report import Report, build_report
from nav2_triage.interfaces.report import render_report

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "examples/incidents"
SAMPLE = CASES / "stale.report.html"


def embedded(html: str) -> str:
    return html.split('id="report-data">', 1)[1].split("</script>", 1)[0]


def test_portable_bundle():
    html = SAMPLE.read_text("utf-8")
    schema = json.loads((ROOT / "contracts/v1/report.schema.json").read_text("utf-8"))
    Draft202012Validator.check_schema(schema)
    data = embedded(html)
    Draft202012Validator(schema).validate(json.loads(data))
    report = Report.model_validate_json(data)
    assert report.model_dump(mode="json") == json.loads(data)
    assert render_report(report) == html
    assert report.investigation.model_dump(mode="json") == json.loads(
        (CASES / "stale.investigation.json").read_text("utf-8")
    )
    assert len(report.snapshot.evidence) == 76
    assert not any(token in html for token in ("innerHTML", "eval(", "fetch(", "unsafe-inline"))
    assert "default-src 'none'" in html
    for tag in ("style", "script"):
        (asset,) = re.findall(f"<{tag}>(.*?)</{tag}>", html, flags=re.S)
        digest = base64.b64encode(hashlib.sha256(asset.encode()).digest()).decode("ascii")
        assert f"{tag}-src 'sha256-{digest}'" in html


@pytest.mark.parametrize(
    "change", ["snapshot", "row", "missing", "duplicate", "motion", "decision"]
)
def test_report_rejects_drift(change):
    data = json.loads(embedded(SAMPLE.read_text("utf-8")))
    snap = data["snapshot"]
    rows = snap["evidence"]
    diagnosis = data["diagnosis"]
    if change == "snapshot":
        snap["recording_sha256"] = "a" * 64
    if change == "row":
        rows[0]["sample"]["ordinal"] += 1
    if change == "missing":
        ref = data["investigation"]["trace"]["receipts"][1]["result"]["evidence_ids"][0]
        rows.remove(next(row for row in rows if row["evidence_id"] == ref))
    if change == "duplicate":
        rows.append(rows[0])
    if change == "motion":
        diagnosis["velocity_chain"][2]["onset_ns"] = "2000000001"
    if change == "decision":
        data["investigation"]["decision"]["reason"] = "unsupported"
    with pytest.raises(ValidationError):
        Report.model_validate_json(json.dumps(data))


def test_external_strings_cannot_change_document_structure(update):
    text = '</script><!--<script>&"\u2028中文<img src=x onerror=alert(1)>'
    case = update(deployment={"config_id": "test", "stop_polygons": [text]})
    report = build_report(case, Investigator(McapReader(), ScriptedModel()))
    html = render_report(report)
    assert html.count("</script>") == 2
    assert not set("<>&").intersection(embedded(html))
    assert json.loads(embedded(html))["snapshot"]["deployment"]["stop_polygons"] == [text]
    assert str(case.parent) not in html

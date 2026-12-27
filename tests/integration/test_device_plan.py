"""One recording, distinct capability sets. No model service or network."""

import json
import shutil
from pathlib import Path

import pytest

from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.compatibility import check_compatibility, plan_profile
from nav2_triage.application.diagnose import diagnose_incident
from nav2_triage.application.investigate import Investigator
from nav2_triage.application.ports import InputError
from nav2_triage.application.profile import apply_device
from nav2_triage.application.report import build_report

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


def bind(tmp_path, kind):
    for name in ("ackermann.json", "steering.mcap"):
        shutil.copyfile(EXAMPLES / "motion" / name, tmp_path / name)
    dest = tmp_path / f"{kind}.json"
    apply_device(tmp_path / "ackermann.json", EXAMPLES / "devices" / f"{kind}.json", dest)
    return dest


@pytest.mark.parametrize(
    ("kind", "drop_scan", "count", "reason"),
    [
        ("amr", False, 5, "configured_polygon_stop"),
        ("base", False, 3, "navigation_unavailable"),
        ("amr", True, 4, "observation_unavailable"),
    ],
)
def test_capabilities_and_observed_signals(tmp_path, kind, drop_scan, count, reason):
    path = bind(tmp_path, kind)
    if drop_scan:
        data = json.loads(path.read_bytes())
        data["topics"]["observation"] = "/missing"
        path.write_text(json.dumps(data), encoding="utf-8")
    reader = McapReader()
    check = check_compatibility(path, reader)
    report = build_report(path, Investigator(reader, ScriptedModel()))
    assert report.plan == check.plan
    trace = report.investigation.trace
    assert len(trace.tools) == count
    assert tuple(t.name for t in trace.tools) == report.plan.enabled_tools
    assert report.diagnosis.decision == diagnose_incident(path, reader).decision
    assert report.diagnosis.decision.reason == reason
    assert trace.reason == ("submit" if count == 5 else "collect")


def test_unavailable_domain_does_not_fall_back_to_navigation(tmp_path):
    reader = McapReader()
    assert plan_profile(EXAMPLES / "devices/arm.json").status == "unsupported"
    path = bind(tmp_path, "arm")
    assert check_compatibility(path, reader).status == "blocked"
    with pytest.raises(InputError, match="D01 unavailable"):
        Investigator(reader, ScriptedModel()).investigate(path)
    with pytest.raises(InputError, match="D01 unavailable"):
        diagnose_incident(path, reader)

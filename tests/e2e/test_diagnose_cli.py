import json
import subprocess
from pathlib import Path

from nav2_triage.domain.verdict import Diagnosis

CASE = Path(__file__).resolve().parents[2] / "examples/incidents/stale.json"


def test_diagnosis_can_be_traced_to_monitor_message():
    raw = subprocess.check_output(["nav2-triage", "diagnose", CASE, "--json"])
    result = Diagnosis.model_validate_json(raw)
    ref = result.observation.evidence_ids[0]
    evidence = json.loads(
        subprocess.check_output(
            ["nav2-triage", "locate", CASE, ref, "--run-id", result.run_id, "--json"]
        )
    )
    assert evidence["sample"]["monitor"] == {"action_type": 1, "polygon_name": "invalid source"}
    assert evidence["input_sha256"] == result.input_sha256


def test_human_report_distinguishes_inconclusive_from_error():
    step = subprocess.run(
        ["nav2-triage", "diagnose", CASE.with_name("uncertain.json")],
        text=True,
        capture_output=True,
        check=True,
    )
    assert "inconclusive" in step.stdout and "mixed_domains" in step.stdout
    assert not step.stderr

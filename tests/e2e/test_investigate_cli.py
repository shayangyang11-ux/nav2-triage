import json
import subprocess
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from nav2_triage.application.investigate import Investigation
from nav2_triage.harness.protocol import ACTIONS

ROOT = Path(__file__).resolve().parents[2]
CASE = ROOT / "examples/incidents/stale.json"


def schema(name):
    doc = json.loads((ROOT / f"contracts/v1/{name}.schema.json").read_text("utf-8"))
    Draft202012Validator.check_schema(doc)
    return Draft202012Validator(doc)


def launch(*args, code=0):
    proc = subprocess.run(
        ["nav2-triage", "investigate", CASE, *args, "--json"], capture_output=True, check=False
    )
    assert proc.returncode == code and not proc.stderr
    return json.loads(proc.stdout)


def test_cli_trace_and_action_contracts():
    result = launch()
    schema("investigation").validate(result)
    action = result["trace"]["accepted"]
    schema("action").validate(action)
    assert ACTIONS.validate_json(json.dumps(action)).verdict == "mechanism_supported"
    assert (
        Investigation.model_validate_json(json.dumps(result)).decision.reason
        == "invalid_source_with_stale_scan"
    )


@pytest.mark.parametrize(
    ("args", "reason"),
    [
        (["--max-steps", "1"], "step_limit"),
        (["--max-tools", "0"], "tool_limit"),
        (["--max-tokens", "1"], "token_limit"),
    ],
)
def test_cli_exhaustion_is_structured_failure(args, reason):
    result = launch(*args, code=3)
    schema("investigation").validate(result)
    assert result["trace"]["reason"] == reason
    assert result["decision"] is None


def test_cannot_raise_host_caps():
    assert launch("--max-steps", "9", code=2)["code"] == "usage"

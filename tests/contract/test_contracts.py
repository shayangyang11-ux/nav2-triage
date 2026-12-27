import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from nav2_triage.domain.evidence import Evidence, Preflight
from nav2_triage.domain.incident import Failure, Inspection, Manifest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("name", "model"),
    [
        ("manifest", Manifest),
        ("inspection", Inspection),
        ("error", Failure),
        ("preflight", Preflight),
        ("evidence", Evidence),
    ],
)
def test_public_contract_matches_runtime(name, model):
    schema = json.loads((ROOT / "contracts" / "v1" / f"{name}.schema.json").read_text("utf-8"))
    Draft202012Validator.check_schema(schema)
    if name == "error":
        payload = '{"schema_version":"1","status":"error","code":"invalid_path","message":"x","exit_code":2}'
    else:
        payload = (ROOT / "examples" / "stop" / f"{name}.json").read_text("utf-8")
    Draft202012Validator(schema).validate(json.loads(payload))
    result = model.model_validate_json(payload)
    assert result.model_dump(mode="json", exclude_unset=True) == json.loads(payload)

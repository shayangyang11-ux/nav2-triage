import json
import subprocess
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
CASE = ROOT / "examples/incidents/stale.json"


def test_archived_cli_commands(tmp_path):
    db = tmp_path / "local.sqlite"

    def invoke(*args, expected=0):
        proc = subprocess.run(
            ["nav2-triage", *args, "--db", db, "--json"], capture_output=True, timeout=25
        )
        assert proc.returncode == expected and not proc.stderr, proc.stdout
        return json.loads(proc.stdout)

    result = invoke("investigate", CASE)
    rid = result["trace"]["run_id"]
    log = invoke("history")
    schema = json.loads((ROOT / "contracts/v1/history.schema.json").read_text("utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(log)
    assert log["runs"][0]["run_id"] == rid
    assert invoke("replay", rid, "--policy") == result
    assert invoke("cancel", rid) == result
    assert invoke("replay", "0" * 32, expected=2)["code"] == "unknown_run"

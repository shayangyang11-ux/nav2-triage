import json
import subprocess


def run_cli(command, *args, expected=0):
    proc = subprocess.run(
        ["nav2-triage", command, *map(str, args), "--json"],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == expected, proc.stdout
    assert not proc.stderr
    return json.loads(proc.stdout)


def test_preflight_to_verified_reference(case):
    result = run_cli("preflight", case)
    sample = result["evidence"][2]
    assert sample["sample"]["log_ns"] == "1300000000"
    assert sample["sample"]["velocity"]["linear_x_m_s"] == 0.0
    assert run_cli("locate", case, sample["evidence_id"], "--run-id", result["run_id"]) == sample
    error = run_cli("locate", case, sample["evidence_id"], "--run-id", "f" * 32, expected=2)
    assert error["code"] == "evidence_not_found"


def test_malformed_reference_and_missing_run(case):
    assert run_cli("locate", case, "abc", expected=2)["code"] == "usage"
    assert (
        run_cli("locate", case, "abc", "--run-id", "abc", expected=2)["code"]
        == "invalid_evidence_id"
    )
    assert (
        run_cli("locate", case, "f" * 64, "--run-id", "abc", expected=2)["code"] == "invalid_run_id"
    )

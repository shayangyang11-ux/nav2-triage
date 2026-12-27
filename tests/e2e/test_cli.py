import json
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from nav2_triage.interfaces.cli import execute

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "stop"


def launch(*args: object):
    return subprocess.run(
        ["nav2-triage", "inspect", *map(str, args)],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def test_cli_matches_published_sample(case):
    result = launch(case, "--json")
    assert result.returncode == 0
    assert result.stderr == ""
    expected = json.loads((EXAMPLE / "inspection.json").read_text("utf-8"))
    assert json.loads(result.stdout) == expected


def test_human_output(case):
    result = launch(case)
    assert result.returncode == 0
    assert "12 messages" in result.stdout and "cmd_vel_nav" in result.stdout


@pytest.mark.parametrize("mode", ["corrupt", "missing", "usage"])
def test_structured_errors(case, mode):
    if mode == "corrupt":
        (case.parent / "stop.mcap").write_bytes(b"not a recording")
    if mode == "missing":
        case = case.parent / "missing.json"
    result = launch("--json") if mode == "usage" else launch(case, "--json")
    failure = json.loads(result.stdout)
    assert failure["status"] == "error"
    assert failure["exit_code"] == result.returncode == 2
    assert (
        failure["code"]
        == {"corrupt": "invalid_mcap", "missing": "missing_manifest", "usage": "usage"}[mode]
    )


def test_io_failure_is_distinct_from_bad_input(case, capsys):
    reader = Mock()
    reader.inspect.side_effect = OSError("sensitive local path")
    assert execute(["inspect", str(case), "--json"], reader) == 3
    result = capsys.readouterr()
    assert "sensitive" not in result.out
    assert json.loads(result.out)["code"] == "io_error"

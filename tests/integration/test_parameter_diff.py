"""A candidate must never change the original incident or borrow its evidence references."""

import json
from pathlib import Path

import pytest

from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.parameter_diff import compare_parameters
from nav2_triage.application.ports import InputError
from nav2_triage.application.preflight import locate
from nav2_triage.interfaces.cli import execute

ROOT = Path(__file__).resolve().parents[2] / "examples/configuration"
CASE = ROOT / "single.json"


def candidate(tmp_path, old, new):
    path = tmp_path / "next.yaml"
    text = (ROOT / "monitor.yaml").read_text("utf8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf8")
    return path


def test_single_read_and_distinct_evidence(tmp_path):
    class Counting(McapReader):
        calls = 0

        def read_window(self, recording, manifest):
            self.calls += 1
            return super().read_window(recording, manifest)

    reader = Counting()
    path = candidate(tmp_path, "source_timeout: 0.5", "source_timeout: 0.8")
    diff = compare_parameters(CASE, path, reader)
    assert reader.calls == 1
    assert diff.impact == "decision_changed" and diff.attention == ("longer_scan_timeout",)
    a, b = diff.baseline, diff.candidate
    assert (a.observation.state, b.observation.state) == ("stale", "fresh")
    assert a.observation.scan_age_ns == b.observation.scan_age_ns == "585000000"
    assert a.input_sha256 != b.input_sha256
    assert locate(CASE, reader, diff.run_id, a.observation.evidence_ids[0])
    with pytest.raises(InputError, match="No matching observation"):
        locate(CASE, reader, diff.run_id, b.observation.evidence_ids[0])


def test_source_inheritance_and_missing_node(tmp_path):
    diff = compare_parameters(CASE, ROOT / "multiple.yaml", McapReader())
    item = next(c for c in diff.changes if c.field == "source.front.timeout_ns")
    assert item.before.value == item.after.value
    assert item.before.origin == "explicit" and item.after.origin == "inherited"
    assert item.before.line == 13 and item.after.line == 6
    assert diff.candidate.review.status == "limited"
    absent = candidate(tmp_path, "collision_monitor", "other")
    blocked = compare_parameters(CASE, absent, McapReader())
    assert blocked.impact == "unresolved" and not blocked.changes
    assert blocked.attention == ("check_evidence",)


def test_cosmetic_changes_are_not_setting_changes(tmp_path):
    path = candidate(tmp_path, "/demo/collision_monitor:", "# revision\n/demo/collision_monitor:")
    diff = compare_parameters(CASE, path, McapReader())
    assert diff.baseline.file_sha256 != diff.candidate.file_sha256
    assert not diff.changes and diff.impact == "same_supported_settings"


def test_cli_flags_lost_zone_and_does_not_overwrite(tmp_path, capsys):
    page = tmp_path / "compare.html"
    args = [
        "configuration-diff",
        str(ROOT / "protection.json"),
        str(ROOT / "disabled.yaml"),
        "--html",
        str(page),
        "--json",
    ]
    assert execute(args, McapReader()) == 1
    result = json.loads(capsys.readouterr().out)
    assert "stop_zone_removed" in result["attention"]
    assert "FrontStop" in page.read_text("utf8")
    assert execute(args, McapReader()) == 2
    assert json.loads(capsys.readouterr().out)["code"] == "output_exists"

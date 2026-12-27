"""Exercise two real Git comparisons and fail closed on missing or unrelated evidence."""

import json
import shutil
from hashlib import sha256
from pathlib import Path

import pytest

from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.adapters.storage.git_project import LocalGit
from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import ProjectDiff, Revision, compare_project
from nav2_triage.interfaces.cli import execute
from nav2_triage.interfaces.project_diff import render_project
from scripts import run_jazzy
from scripts.make_project_example import create

ROOT = Path(__file__).resolve().parents[2]
CASE = ROOT / "examples/configuration/single.json"
CONFIG = "config/monitor.yaml"
SOURCE = "src/scan_adapter.py"


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    if not shutil.which("git"):
        pytest.skip("Local Git required for the project adapter")
    root = tmp_path_factory.mktemp("project") / "local repo"
    create(root)
    (root / CONFIG).write_bytes(b"uncommitted changes")
    (root / SOURCE).write_bytes(b"do not read")
    return root


def test_pinned_sources_and_unchanged_config(repo, tmp_path, capsys):
    page = tmp_path / "diff.html"
    args = [
        "project-diff",
        str(CASE),
        str(repo),
        "--config",
        CONFIG,
        "--source",
        SOURCE,
        "--base",
        "recorded",
        "--candidate",
        "fixed",
        "--html",
        str(page),
        "--json",
    ]
    assert execute(args, McapReader(), project=LocalGit()) == 1
    report = ProjectDiff.model_validate_json(capsys.readouterr().out)
    assert report.parameters.impact == "same_supported_settings"
    assert report.review_required and report.base_commit != report.candidate_commit
    (source,) = report.sources
    for revision, digest in (("before", source.base_sha256), ("after", source.candidate_sha256)):
        assert (
            digest
            == sha256(
                (ROOT / f"scripts/jazzy_bench/adapter_{revision}.py").read_bytes()
            ).hexdigest()
        )
    assert any(e.side == "candidate" and "timestamp" in e.cues for e in source.lines)
    html = page.read_text("utf8")
    assert "return acquired_ns" in html and "do not read" not in html
    assert (repo / CONFIG).read_bytes() == b"uncommitted changes"
    assert LocalGit().snapshot(repo, report.base_commit, (CONFIG,)).commit == report.base_commit
    saved = tmp_path / "project.json"
    saved.write_text(report.model_dump_json(), encoding="utf8")
    pair = {"before": source.base_sha256, "after": source.candidate_sha256}
    run_jazzy.match_adapter(saved, pair)
    with pytest.raises(InputError) as error:
        run_jazzy.match_adapter(saved, {"before": pair["after"], "after": pair["before"]})
    assert error.value.code == "source_mismatch"


def test_threshold_only_changes_interpretation(repo):
    report = compare_project(
        CASE, repo, "HEAD", "relaxed", CONFIG, (SOURCE,), McapReader(), LocalGit()
    )
    assert report.sources[0].status == "unchanged"
    diff = report.parameters
    assert diff.attention == ("longer_scan_timeout",)
    assert diff.baseline.observation.state == "stale"
    assert diff.candidate.observation.state == "fresh"
    assert diff.changes[0].before.line == diff.changes[0].after.line == 13


def test_wrong_baseline_blocks_evidence(repo, capsys):
    args = [
        "project-diff",
        str(CASE),
        str(repo),
        "--config",
        CONFIG,
        "--base",
        "relaxed",
        "--candidate",
        "fixed",
        "--json",
    ]
    assert execute(args, McapReader(), project=LocalGit()) == 2
    assert json.loads(capsys.readouterr().out)["code"] == "baseline_mismatch"


@pytest.mark.parametrize(
    "name", ["../outside.py", ".git/private.py", "*.py", "src\\foo.py", "src/a.env"]
)
def test_unsafe_file_selections_rejected_before_git(name):
    with pytest.raises(InputError) as caught:
        compare_project(CASE, ROOT, "HEAD", "fake", CONFIG, (name,), McapReader(), LocalGit())
    assert caught.value.code == "invalid_path"


def test_reject_revision_expression(repo):
    with pytest.raises(InputError) as caught:
        LocalGit().snapshot(repo, "HEAD:secrets", (CONFIG,))
    assert caught.value.code == "invalid_revision"


def test_escaped_source_and_limited_edits():
    class Files:
        data = b"# <script>source_timeout</script>\n"

        def snapshot(self, root, ref, paths):
            files = {CONFIG: (CASE.parent / "monitor.yaml").read_bytes()}
            if ref == "b":
                files[SOURCE] = self.data
            return Revision(ref * 40, files)

    project = Files()

    def run():
        return compare_project(CASE, ROOT, "a", "b", CONFIG, (SOURCE,), McapReader(), project)

    report = run()
    assert report.sources[0].status == "added"
    assert "&lt;script&gt;" in render_project(report)
    assert "<script>" not in render_project(report)
    project.data = b"line\n" * 161
    with pytest.raises(InputError) as caught:
        run()
    assert caught.value.code == "diff_budget"

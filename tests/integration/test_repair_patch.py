"""Isolated changes, immutable evidence and human decision transitions."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from nav2_triage.adapters.models.repair import SourcePlanner
from nav2_triage.adapters.recording.launch import StaticLaunch
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.adapters.storage.git_project import LocalGit
from nav2_triage.adapters.storage.patches import LocalPatches
from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import Revision
from nav2_triage.application.repair_patch import PatchStatus, prepare_patch
from nav2_triage.application.source_index import index_snapshot
from nav2_triage.application.stamp_patch import transform
from nav2_triage.interfaces.cli import execute
from scripts.make_project_example import create
from scripts.regression_case import main as regression_case
from scripts.run_patch_regression import main as regression

ROOT = Path(__file__).resolve().parents[2] / "examples/configuration"
SOURCE = (ROOT / "publisher/scan_bridge.py").read_bytes()
TARGET = "src/scan_bridge.py"


def cli(*args):
    return execute(
        [*map(str, args), "--json"],
        McapReader(),
        project=LocalGit(),
        launch=StaticLaunch(),
        source_planner=SourcePlanner(),
        patch_store=LocalPatches(),
    )


def generate(repo, folder, ext="xml"):
    return cli(
        "launch-trace",
        ROOT / "single.json",
        repo,
        "--revision",
        "publisher",
        "--launch",
        f"launch/monitor.launch.{ext}",
        "--share",
        "demo_bringup=.",
        "--plan-source",
        TARGET,
        "--patch-workspace",
        folder,
    )


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    if not shutil.which("git"):
        pytest.skip("Git required")
    directory = tmp_path_factory.mktemp("isolated")
    repo = directory / "project"
    create(repo)
    workspace = directory / "preview"
    assert generate(repo, workspace) == 1
    return repo, workspace


@pytest.fixture
def pending(sample, tmp_path):
    repo, workspace = sample
    folder = shutil.copytree(workspace, tmp_path / "review")
    _, _, status = LocalPatches().read(folder)
    return repo, folder, status.review_id


def decide(folder, review_id, decision, *args):
    return cli(
        "patch-review",
        folder,
        "--decision",
        decision,
        "--reviewer",
        "tester",
        "--expected",
        review_id,
        *args,
    )


def test_approve_and_withdraw_only_touch_the_selected_copy(pending, capsys):
    repo, folder, review_id = pending
    assert not (repo / TARGET).exists()
    assert cli("patch-review", folder) == 0
    status = PatchStatus.model_validate_json(capsys.readouterr().out)
    assert not status.history and status.active_file == "baseline.py"
    assert (
        decide(folder, review_id, "approve", "--repository", repo, "--confirm-acquisition-clock")
        == 0
    )
    approved = PatchStatus.model_validate_json(capsys.readouterr().out)
    assert (folder / approved.active_file).read_bytes() == (folder / "candidate.py").read_bytes()
    assert (folder / approved.active_file).read_bytes() != SOURCE
    assert decide(folder, review_id, "withdraw") == 0
    withdrawn = PatchStatus.model_validate_json(capsys.readouterr().out)
    assert (folder / withdrawn.active_file).read_bytes() == SOURCE
    assert [r.decision for r in withdrawn.history] == ["approve", "withdraw"]
    assert LocalPatches().read(folder)[2] == withdrawn
    assert (
        decide(folder, review_id, "approve", "--repository", repo, "--confirm-acquisition-clock")
        == 2
    )
    assert not (repo / TARGET).exists()


def test_reject_and_incomplete_approval(pending):
    repo, folder, key = pending
    assert decide(folder, "0" * 64, "reject") == 2
    assert decide(folder, key, "approve", "--repository", repo) == 2
    assert decide(folder, key, "approve", "--confirm-acquisition-clock") == 2
    assert decide(folder, key, "withdraw") == 2
    assert not (folder / "decision").exists()
    assert decide(folder, key, "reject") == 0
    assert (folder / "decision/active.py").read_bytes() == SOURCE
    assert decide(folder, key, "withdraw") == 2


@pytest.mark.parametrize(
    "name", ["baseline.py", "candidate.py", "change.patch", "preview.json", "review.html"]
)
def test_modified_file_blocks_approval(pending, name):
    repo, folder, key = pending
    with (folder / name).open("ab") as out:
        out.write(b"\n# unexpected change")
    assert decide(folder, key, "approve", "--repository", repo, "--confirm-acquisition-clock") == 2
    assert not (folder / "decision").exists()


def test_protected_or_occupied_location(sample, tmp_path, capsys):
    repo, workspace = sample
    assert generate(repo, repo / "work") == 2
    assert not (repo / "work").exists()
    assert generate(repo, workspace) == 2
    capsys.readouterr()
    assert generate(repo, tmp_path / "hold", "py") == 1
    assert json.loads(capsys.readouterr().out)["status"] == "advice_gate"
    assert not (tmp_path / "hold").exists()


def test_pinned_protection_rechecked(sample):
    repo, workspace = sample
    plan = LocalPatches().read(workspace)[0].preview.plan

    class Drift(LocalGit):
        def snapshot(self, root, ref, paths):
            assert ref == plan.index.commit
            pinned = super().snapshot(root, ref, paths)
            pinned.files["config/monitor.yaml"] += b"\nsource_timeout: 9"
            return pinned

    with pytest.raises(InputError, match="configuration"):
        prepare_patch(plan, repo, Drift())


def site(data):
    return index_snapshot(Revision("1" * 40, {TARGET: data}), "/demo/scan").site


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (b"= msg.header.stamp", b"= self.get_clock().now()"),
        (
            b"msg.header.stamp = self.first_stamp",
            b"msg.header.stamp = self.first_stamp  # preserve",
        ),
        (b"self.forward, 10", b"self.another_callback, 10"),
        (b"if self.first_stamp is None:", b"if self.first_stamp:"),
        (b"self.first_stamp = None", b"self.first_stamp = initial"),
    ],
)
def test_a_reviewable_line_alone_cannot_authorize_a_change(before, after):
    data = SOURCE.replace(before, after)
    location = site(data)
    assert location is not None
    with pytest.raises(InputError, match="first-frame"):
        transform(data, location)


@pytest.mark.parametrize("ending", [b"\n", b"\r\n", b""])
def test_git_applies_exactly_one_deletion(tmp_path, ending):
    if not shutil.which("git"):
        pytest.skip("Git required")
    source = SOURCE.rstrip(b"\r\n").replace(b"\r\n", b"\n").replace(b"\n", ending or b"\n") + ending
    candidate, diff = transform(source, site(source))
    assert candidate == source.replace(
        b"        msg.header.stamp = self.first_stamp" + (ending or b"\n"), b""
    )
    checkout = tmp_path / "scratch"
    (checkout / "src").mkdir(parents=True)
    (checkout / TARGET).write_bytes(source)
    subprocess.run(["git", "init", "--template=", "-q"], cwd=checkout, check=True)
    # Match the raw Git blobs regardless of the Windows checkout policy.
    subprocess.run(
        ["git", "-c", "core.autocrlf=false", "apply", "--no-index", "-"],
        input=diff,
        cwd=checkout,
        check=True,
    )
    assert (checkout / TARGET).read_bytes() == candidate


def test_experiment_requires_current_approved_snapshot(pending):
    repo, folder, review_id = pending
    check = ["--check", "--repository", str(repo), "--workspace", str(folder), "--expected"]
    assert regression([*check, review_id]) == 2
    assert (
        decide(folder, review_id, "approve", "--repository", repo, "--confirm-acquisition-clock")
        == 0
    )
    assert regression([*check, "0" * 64]) == 2
    assert regression([*check, review_id]) == 0
    assert decide(folder, review_id, "withdraw") == 0
    assert regression([*check, review_id]) == 2
    assert (
        regression_case(
            [
                "run",
                str(ROOT.parent / "regression/bridge"),
                *check[1:],
                review_id,
                "--output",
                str(folder.parent / "withdrawn-case"),
            ]
        )
        == 2
    )
    assert not (folder.parent / "withdrawn-case/run").exists()

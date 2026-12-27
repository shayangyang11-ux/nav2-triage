"""Offline review must remain bound to one recording, one Git commit and one site."""

import json
import shutil
from hashlib import sha256
from pathlib import Path

import pytest
from pydantic import ValidationError

from nav2_triage.adapters.models.repair import SourcePlanner
from nav2_triage.adapters.recording.launch import StaticLaunch
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.adapters.storage.git_project import LocalGit
from nav2_triage.application.launch_trace import prepare_launch
from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import Revision
from nav2_triage.application.repair_advice import advise
from nav2_triage.application.repair_plan import RepairPlan, plan_repair
from nav2_triage.harness.protocol import Inspect, Submit
from nav2_triage.interfaces.cli import execute
from scripts.make_project_example import create

ROOT = Path(__file__).resolve().parents[2] / "examples/configuration"
SOURCE = (ROOT / "publisher/scan_bridge.py").read_bytes()
PATH = "src/scan_bridge.py"


class Sources:
    def __init__(self, **files):
        self.files = files

    def snapshot(self, root, ref, paths):
        assert ref == "a" * 40
        return Revision(ref, self.files)


class Inputs:
    def snapshot(self, root, ref, paths):
        assert PATH not in paths
        files = {
            "config/monitor.yaml": ROOT / "monitor.yaml",
            "config/site.yaml": ROOT / "launch/site.yaml",
        }
        return Revision("a" * 40, {p: files.get(p, ROOT / p).read_bytes() for p in paths})


@pytest.fixture(scope="module")
def advice():
    return advise(
        prepare_launch(
            ROOT / "single.json",
            ROOT,
            "HEAD",
            "launch/monitor.launch.xml",
            {},
            McapReader(),
            Inputs(),
            StaticLaunch(),
        )
    )


def test_cli_uses_only_committed_blobs_and_checks_report(tmp_path, capsys):
    if not shutil.which("git"):
        pytest.skip("Git required")
    repo = tmp_path / "project"
    create(repo)
    local = repo / PATH
    local.write_text("raise AssertionError('uncommitted')", encoding="utf8")
    page = tmp_path / "plan.html"
    args = [
        "launch-trace",
        str(ROOT / "single.json"),
        str(repo),
        "--revision",
        "publisher",
        "--launch",
        "launch/monitor.launch.xml",
        "--plan-source",
        PATH,
        "--plan-source",
        "src/scan_adapter.py",
        "--json",
        "--html",
        str(page),
    ]
    assert (
        execute(
            args,
            McapReader(),
            project=LocalGit(),
            launch=StaticLaunch(),
            source_planner=SourcePlanner(),
        )
        == 1
    )
    raw = capsys.readouterr().out
    plan = RepairPlan.model_validate_json(raw)
    assert plan.status == "review_target"
    site = plan.target.site
    assert site.file.sha256 == sha256(SOURCE).hexdigest()
    assert site.line_sha256 == sha256(SOURCE.splitlines()[16]).hexdigest()
    assert site.node == "/demo/scan_bridge" and site.topic == "/demo/scan"
    assert (site.publisher_line, site.stamp_line, site.publish_line) == (10, 17, 18)
    assert (
        site.symbol == "ScanBridge.forward" and plan.index.commit == plan.advice.basis.inputs.commit
    )
    assert plan.trace.metrics.executions == 3 and plan.trace.metrics.steps == 4
    assert plan.target.scan_id == plan.advice.event_check.frames[-1].evidence_id
    assert plan.advice.proposal.keep_timeout_ns == "500000000"
    assert len(plan.advice.proposal.verification) == 6
    assert "uncommitted" in local.read_text() and "uncommitted" not in raw
    assert site.symbol in page.read_text("utf8")
    for field in ("target", "index"):
        changed = json.loads(raw)
        changed[field]["site"]["stamp_line"] = 9
        with pytest.raises(ValidationError):
            RepairPlan.model_validate_json(json.dumps(changed))


@pytest.mark.parametrize(
    ("before", "after", "reason"),
    [
        ('"scan", 10', "topic, 10", "unresolved_declaration"),
        ('"scan", 10', '"other", 10', "no_publisher"),
        ("LaserScan,", "OtherType,", "unresolved_declaration"),
        ("class ScanBridge", "Node = object\nclass ScanBridge", "unresolved_declaration"),
        ("publish(msg)", "publish(other)", "unresolved_flow"),
        (
            "msg.header.stamp = self.first_stamp",
            "if msg:\n            msg.header.stamp = self.first_stamp",
            "unresolved_flow",
        ),
        (
            "self.output.publish(msg)",
            "msg = other\n        self.output.publish(msg)",
            "unresolved_flow",
        ),
        (
            "self.output.publish(msg)",
            "self.output.publish(msg)\n        self.output.publish(msg)",
            "unresolved_flow",
        ),
    ],
)
def test_uncertain_flow_never_becomes_a_target(advice, before, after, reason):
    source = SOURCE.replace(before.encode(), after.encode())
    plan = plan_repair(advice, ROOT, Sources(**{PATH: source}), (PATH,), SourcePlanner())
    assert plan.status == "request_source" and plan.target is None
    assert plan.trace.accepted.need == reason


def test_competing_publishers_and_no_source_disclosure(advice):
    seen = []

    class Spy(SourcePlanner):
        def select(self, context):
            seen.append(context.model_dump_json())
            return super().select(context)

    files = {PATH: SOURCE, "second.py": SOURCE + b"\nraise Exception('private_marker')\n"}
    plan = plan_repair(advice, ROOT, Sources(**files), tuple(files), Spy())
    assert plan.trace.accepted.need == "ambiguous_publisher"
    assert len(seen) == 3 and plan.target is None
    assert "private_marker" not in plan.model_dump_json()
    assert all(
        word not in "".join(seen) for word in (PATH, "ScanBridge", "private_marker", "first_stamp")
    )


@pytest.mark.parametrize("attack", ["early", "threshold", "foreign", "write"])
def test_untrusted_planner_cannot_grant_itself_a_target(advice, attack):
    class Rogue(SourcePlanner):
        def select(self, context):
            if attack == "early":
                return Submit(kind="submit", verdict="preserve_acquisition_stamp", citations=())
            if attack == "write":
                return Inspect(kind="inspect", tool="write_file", arguments=context.scope)
            action = super().select(context)
            if isinstance(action, Submit):
                if attack == "threshold":
                    return action.model_copy(update={"verdict": "increase_timeout"})
                return action.model_copy(update={"citations": action.citations[:-1]})
            return action

    plan = plan_repair(advice, ROOT, Sources(**{PATH: SOURCE}), (PATH,), Rogue())
    assert plan.status == "planner_failed" and not plan.target and not plan.trace.accepted


def test_gate_before_source_read(tmp_path, capsys):
    args = [
        "launch-trace",
        str(ROOT / "single.json"),
        str(tmp_path),
        "--launch",
        "launch/monitor.launch.py",
        "--share",
        "demo_bringup=.",
        "--plan-source",
        PATH,
        "--json",
    ]
    assert execute(args, McapReader(), project=Inputs(), launch=StaticLaunch()) == 1
    plan = RepairPlan.model_validate_json(capsys.readouterr().out)
    assert plan.status == "advice_gate" and plan.advice.status == "hold_protection"
    assert not plan.index and not plan.trace and not plan.target


@pytest.mark.parametrize(
    "paths",
    [("../x.py",), ("x.cpp",), (PATH, PATH), ("missing.py",), tuple(f"{i}.py" for i in range(9))],
)
def test_selection_closed(advice, paths):
    with pytest.raises(InputError):
        plan_repair(advice, ROOT, Sources(), paths, SourcePlanner())


def test_mismatched_revision_rejected_before_parsing(advice):
    class Moved:
        def snapshot(self, root, ref, paths):
            return Revision("b" * 40, {PATH: SOURCE})

    with pytest.raises(InputError, match="launch commit"):
        plan_repair(advice, ROOT, Moved(), (PATH,), SourcePlanner())

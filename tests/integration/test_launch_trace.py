"""Check static launch resolution, source provenance and refusal to execute dynamic code."""

import json
import shutil
from pathlib import Path

import pytest

from nav2_triage.adapters.recording.launch import StaticLaunch
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.adapters.storage.git_project import LocalGit
from nav2_triage.application.launch_trace import LaunchTrace, trace_launch
from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import Revision
from nav2_triage.interfaces.cli import execute
from scripts.make_project_example import create

ROOT = Path(__file__).resolve().parents[2] / "examples/configuration"
CASE = ROOT / "single.json"
NODE = "/demo/collision_monitor"
XML = (ROOT / "launch/monitor.launch.xml").read_text("utf8")
PYTHON = (ROOT / "launch/monitor.launch.py").read_text("utf8")


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    if not shutil.which("git"):
        pytest.skip("Local Git required for the launch integration")
    root = tmp_path_factory.mktemp("launch") / "robot"
    create(root)
    return root


@pytest.mark.parametrize(
    ("ext", "node", "front", "impact"),
    [
        ("py", "650000000", "800000000", "decision_changed"),
        ("xml", "800000000", "500000000", "settings_changed"),
    ],
)
def test_launch_matches_jazzy_readback(repo, tmp_path, capsys, ext, node, front, impact):
    page = tmp_path / "launch.html"
    args = [
        "launch-trace",
        str(CASE),
        str(repo),
        "--revision",
        "overrides",
        "--launch",
        f"launch/monitor.launch.{ext}",
        "--share",
        "demo_bringup=.",
        "--html",
        str(page),
        "--json",
    ]
    assert execute(args, McapReader(), project=LocalGit(), launch=StaticLaunch()) == 1
    report = LaunchTrace.model_validate_json(capsys.readouterr().out)
    assert report.scope == "static_launch_only" and report.review_required
    assert report.parameters.impact == impact
    assert report.parameters.candidate.review.timeout_ns == front
    rows = {r.field: r for r in report.resolutions}
    assert rows["node.source_timeout_ns"].result.value == node
    assert rows["source.rear.timeout_ns"].result.origin == "inherited"
    assert rows["source.rear.timeout_ns"].result.value == node
    selected = rows["source.front.timeout_ns"]
    assert selected.result.value == front
    assert selected.definitions[0].line == 13
    assert [d.literal for d in selected.definitions] == (["0.5", "0.8"] if ext == "py" else ["0.5"])
    assert [d.layer for d in rows["node.source_timeout_ns"].definitions] == (
        [1, 2] if ext == "py" else [1, 2, 3]
    )
    assert "0.95" not in report.model_dump_json()
    assert report.inputs.commit in page.read_text("utf8")
    assert "config/monitor.yaml · L13" in page.read_text("utf8")


class Project:
    def __init__(self, xml=XML):
        self.xml = xml
        self.refs = []

    def snapshot(self, root, ref, paths):
        self.refs.append(ref)
        data = {
            "launch/test.xml": self.xml.encode(),
            "config/monitor.yaml": (ROOT / "monitor.yaml").read_bytes(),
            "config/site.yaml": b"/other/collision_monitor:\n  ros__parameters:\n    source_timeout: 5.0\n",
        }
        return Revision("a" * 40, {p: data[p] for p in paths if p in data})


def trace(project):
    return trace_launch(
        CASE, ROOT, "main", "launch/test.xml", {}, McapReader(), project, StaticLaunch()
    )


def test_unmatched_namespace_and_pinned_revision():
    project = Project()
    report = trace(project)
    assert project.refs == ["main", "a" * 40]
    assert report.inputs.layers[1].kind == "other_node"
    assert report.parameters.candidate.review.timeout_ns == "500000000"


@pytest.mark.parametrize(
    ("old", "new", "code"),
    [
        ("../config/site.yaml", "../../outside.yaml", "invalid_path"),
        ("../config/site.yaml", "../config/absent.yaml", "missing_config"),
        ('namespace="/demo"', 'namespace="/other"', "ambiguous_node"),
        ('namespace="/demo"', 'namespace="$(var ns)"', "unsupported_launch"),
        ("<launch>", "<!DOCTYPE launch><launch>", "unsupported_launch"),
        ("<launch>", '<launch><include file="unknown.xml"/>', "unsupported_launch"),
        ("<param name=", '<param if="true" name=', "unsupported_launch"),
        ("<param name=", '<remap from="a" to="b"/><param name=', "unsupported_launch"),
    ],
)
def test_refuse_uncertain_xml(old, new, code):
    with pytest.raises(InputError) as caught:
        trace(Project(XML.replace(old, new)))
    assert caught.value.code == code


def test_python_never_invokes_dynamic_launch(tmp_path):
    sentinel = tmp_path / "not-written"
    text = PYTHON.replace("0.8", f"open({str(sentinel)!r}, 'w')")
    with pytest.raises(InputError, match="line"):
        StaticLaunch().parse("launch/run.py", text.encode(), NODE, {"demo_bringup": "."})
    assert not sentinel.exists()


def test_missing_share_is_typed_error(repo, capsys):
    args = [
        "launch-trace",
        str(CASE),
        str(repo),
        "--revision",
        "overrides",
        "--launch",
        "launch/monitor.launch.py",
        "--json",
    ]
    assert execute(args, McapReader(), project=LocalGit(), launch=StaticLaunch()) == 2
    assert json.loads(capsys.readouterr().out)["code"] == "missing_share"


def test_duplicate_dictionary_keys_do_not_silently_replace_settings():
    text = PYTHON.replace(
        '{"front.source_timeout": 0.8}',
        '{"front": {"source_timeout": 0.8}, "front": {"enabled": True}}',
    )
    with pytest.raises(InputError, match="line"):
        StaticLaunch().parse("launch/test.py", text.encode(), NODE, {"demo_bringup": "."})

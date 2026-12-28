"""Cross-file attribution must follow selected Git imports, never matching filenames."""

import shutil
from pathlib import Path

import pytest

from evals.project_inquiry import ProjectPlanner, investigate
from nav2_triage.adapters.recording.launch import StaticLaunch
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.adapters.storage.git_project import LocalGit
from nav2_triage.application.launch_trace import prepare_launch
from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import Revision
from nav2_triage.application.publisher_flow import inspect_module, project_modules
from nav2_triage.harness.protocol import Collect, Submit
from scripts.investigate_project import run
from scripts.make_project_example import create

ROOT = Path(__file__).resolve().parents[2] / "examples/configuration"
LAUNCH = "launch/monitor.launch.py"
SHARES = {"demo_bringup": "."}
ENTRY = "sensor.bridge"
MODULES = ("sensor.routing", "sensor.clock", "sensor.original", "sensor.diagnostics")
INPUT = ROOT / "single.json"


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    if not shutil.which("git"):
        pytest.skip("Local Git required")
    folder = tmp_path_factory.mktemp("cross") / "repo"
    create(folder, modules=True)
    # Working tree contents never participate.
    (folder / "src/sensor").mkdir(exist_ok=True)
    (folder / "src/sensor/routing.py").write_text("raise SystemExit", encoding="utf-8")
    return folder


def check(repo, folder, revision="split-cache", modules=MODULES, **kwargs):
    return run(INPUT, repo, revision, LAUNCH, SHARES, "src", ENTRY, modules, folder, **kwargs)


def test_one_line_import_switch_changes_next_check(repo, tmp_path):
    first = check(repo, tmp_path / "cached")
    other = check(repo, tmp_path / "original", "split-original")
    assert first["chain"][0] == other["chain"][0]
    assert first["chain"][0]["input_topic"] == "/demo/raw_scan"
    assert first["chain"][-1]["module"] == "sensor.clock"
    assert other["chain"][-1]["module"] == "sensor.original"
    assert first["next_check"] == "pair_input_output"
    assert other["next_check"] == "inspect_upstream"
    for r in (first, other):
        assert r["files_read"] == r["structural_rule"]["files"] == 3
        assert r["next_check"] == r["structural_rule"]["next_check"]
        assert r["scan"]["pair"][0]["stamp_ns"] == r["scan"]["pair"][1]["stamp_ns"]
        assert r["configuration"]["masking"]
        assert [d["literal"] for d in r["configuration"]["definitions"]] == ["0.5", "0.8"]
        assert r["single_file"] == "unresolved_flow"
        assert len(r["accepted"]["citations"]) == len(r["receipts"]) == 5
        assert all(h["module"] != "sensor.diagnostics" for h in r["chain"])
    assert check(repo, tmp_path / "cached", first["commit"], verify=True) == first
    (tmp_path / "cached/inquiry.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="mismatch"):
        check(repo, tmp_path / "cached", verify=True)


def test_conflicting_declaration_skips_all_python(repo, tmp_path):
    report = check(repo, tmp_path / "report", readback=ROOT / "runtime/py-readback.json")
    assert report["next_check"] == "confirm_deployment"
    assert report["files_read"] == 0
    assert report["configuration"]["readback"]["timing"] == "incomparable"
    assert report["chain"] == []


def test_unselected_target_stops_at_import(repo, tmp_path):
    report = check(repo, tmp_path / "partial", modules=("sensor.routing",))
    assert report["next_check"] == "resolve_source"
    assert report["files_read"] == 2
    assert report["chain"][-1]["finding"] == "outside_selection"
    assert report["chain"][-1]["next_module"] == "sensor.clock"


class UnsafeProposal(ProjectPlanner):
    def select(self, context):
        action = super().select(context)
        if isinstance(action, Collect):
            return Submit(kind="submit", verdict="root_cause", citations=action.citations)
        return action


def test_cannot_upgrade_review_to_causal_claim(repo):
    ctx = prepare_launch(
        INPUT, repo, "split-cache", LAUNCH, SHARES, McapReader(), LocalGit(), StaticLaunch()
    )
    with pytest.raises(InputError, match="correction_limit"):
        investigate(
            ctx,
            None,
            LocalGit(),
            repo,
            project_modules("src", (ENTRY, *MODULES)),
            ENTRY,
            UnsafeProposal(),
        )


@pytest.mark.parametrize(
    ("text", "finding"),
    [
        ("from .bridge import sample as choose\ndef pick(x,s): return choose(x,s)", "cycle"),
        (
            "from .clock import select as choose\nfrom .original import select as choose\ndef pick(x,s): return choose(x,s)",
            "unsupported",
        ),
        ("def pick(x,s): return getattr(x, 'stamp')", "unsupported"),
        ("raise SystemExit\ndef pick(x,s): return x.header.stamp", "unsupported"),
        ("def pick(x,s): return s.setdefault(x.header.frame_id,x.header.stamp)", "frame_cache"),
        ("def pick(x,s): return x.header.stamp", "passthrough"),
        (None, "missing_module"),
    ],
)
def test_never_execute_or_guess_imports(text, finding):
    class Source:
        def snapshot(self, root, commit, paths):
            return Revision(commit, {paths[0]: text.encode()} if text else {})

    paths = project_modules("src", (ENTRY, *MODULES))
    hop = inspect_module(
        Source(), Path("."), "a" * 40, paths, "/demo/scan", "sensor.routing", "pick", (ENTRY,)
    )
    assert hop.finding == finding


@pytest.mark.parametrize(
    ("root", "entry"),
    [("../src", "bridge"), ("src", "sensor..main"), ("src", "bad/path"), ("src", "a.class")],
)
def test_path_scope(root, entry):
    with pytest.raises(InputError):
        project_modules(root, (entry,))


def test_external_layout_and_topic_follow_the_import_not_the_demo():
    files = {
        "driver/io/tx.py": b"""from sensor_msgs.msg import LaserScan
from rclpy.node import Node
from fleet.time import keep as assign

class Forwarder(Node):
    def __init__(self):
        super().__init__("tx", namespace="/bay")
        self.memo = {}
        self.outgoing = self.create_publisher(LaserScan, "front", 10)
        self.listener = self.create_subscription(LaserScan, "/scanner/data", self.copy, 10)

    def copy(self, cloud):
        cloud.header.stamp = assign(cloud, self.memo)
        self.outgoing.publish(cloud)
""",
        "driver/fleet/time.py": b"def keep(data, state): return data.header.stamp",
    }

    class Reader:
        def snapshot(self, root, commit, paths):
            return Revision(commit, {paths[0]: files[paths[0]]})

    args = (Reader(), Path("."), "a" * 40, project_modules("driver", ("io.tx", "fleet.time")))
    first = inspect_module(*args, "/bay/front", "io.tx", "", ())
    assert (first.next_module, first.next_symbol, first.input_topic) == (
        "fleet.time",
        "keep",
        "/scanner/data",
    )
    second = inspect_module(*args, "/bay/front", first.next_module, first.next_symbol, ("io.tx",))
    assert second.finding == "passthrough"
    assert inspect_module(*args, "/other/front", "io.tx", "", ()).finding == "unsupported"

"""The portable probe and desktop importer must agree, including negative evidence."""

import ast
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from jsonschema import Draft202012Validator

from edge import inventory as probe
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.inventory import check_inventory
from nav2_triage.application.ports import InputError
from nav2_triage.interfaces.cli import execute

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "examples/inventory"


def load(name):
    return json.loads((DATA / name).read_text("utf-8"))


def write(folder, payload):
    path = folder / "snapshot.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def validate(name, payload):
    path = ROOT / "contracts/v1" / (name + ".schema.json")
    schema = json.loads(path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(payload)


def test_portable_probe(tmp_path, monkeypatch):
    ast.parse(Path(probe.__file__).read_text("utf-8"), feature_version=(3, 6))

    def put(name, text):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    put("proc/device-tree/model", "Demo\0")
    put("proc/meminfo", "MemTotal:     4003840 kB\n")
    put("etc/os-release", 'PRETTY_NAME="Ubuntu 18.04"\n')
    put("opt/ros/melodic/setup.sh", "")
    put("sys/block/mmcblk1/mmcblk1p3/partition", "3")
    put("sys/block/mmcblk1/device/type", "SD")
    put("sys/block/mmcblk0/device/type", "MMC")
    put("sys/bus/usb/devices/1-2.3/idVendor", "AAAA")
    put("sys/bus/usb/devices/1-2.3/idProduct", "1111")
    put("sys/bus/usb/devices/1-2.3/serial", "PRIVATE_SERIAL")
    put("sys/class/tty/ttyACM7/test", "")
    # Simulate sysfs symlinks without requiring Windows symlink privileges.
    links = {
        tmp_path / "sys/dev/block/root": tmp_path / "sys/block/mmcblk1/mmcblk1p3",
        tmp_path / "sys/class/tty/ttyACM7/device": tmp_path / "sys/bus/usb/devices/1-2.3/interface",
    }
    with monkeypatch.context() as m:
        m.setattr(Path, "resolve", lambda p, **kw: links.get(p, p))
        m.setattr(probe, "graph", lambda v: pytest.fail("Unexpected discovery"))
        payload = probe.collect(tmp_path, "root", "lab-01", {"ROS_VERSION": "1"}, False)
    assert "PRIVATE_SERIAL" not in json.dumps(payload)
    validate("host-inventory", payload)
    host = check_inventory(write(tmp_path, payload)).inventory
    assert (host.root_device, host.root_medium) == ("mmcblk1p3", "SD")
    assert (host.board, host.memory_mib, host.os) == ("Demo", 3910, "Ubuntu 18.04")
    assert host.ros_installations == ("melodic",)
    assert host.usb[0].ttys == ("ttyACM7",)
    assert host.graph_status == "not_requested"


@pytest.mark.parametrize("name", ["geometry_msgs/Twist", "geometry_msgs/msg/Twist"])
def test_only_publishers_are_candidates(name):
    result = probe.published(
        f"Published topics:\n * /drive [{name}] 2 publishers\n\n"
        f"Subscribed topics:\n * /wish [{name}] 1 subscriber\n"
    )
    assert result == [{"topic": "/drive", "types": [name], "publishers": 2}]
    with pytest.raises(ValueError):
        probe.published("Published topics:\nunknown output\nSubscribed topics:\n")


@pytest.mark.parametrize("case", ["timeout", "too_large", "unavailable", "observed"])
def test_discovery_limits(monkeypatch, case):
    process = MagicMock()
    process.wait.return_value = int(case == "unavailable")
    selector = MagicMock()
    selector.select.return_value = [] if case == "timeout" else [True]
    manager = MagicMock()
    manager.__enter__.return_value = selector
    chunks = iter([b"Published topics:\n * /a [demo/msg/A] 1 publisher\nSubscribed topics:\n", b""])
    with monkeypatch.context() as m:
        m.setattr(probe.selectors, "DefaultSelector", lambda: manager)
        m.setattr(probe.os, "read", lambda *_: next(chunks))
        status, topics = probe.graph_output(process, limit=2 if case == "too_large" else 1024)
    assert status == case
    assert bool(topics) == (status == "observed")
    assert process.kill.called == (case in ("timeout", "too_large"))


def test_snapshot_never_overwrites(tmp_path, monkeypatch):
    output = tmp_path / "before.json"
    output.write_bytes(b"keep")
    with monkeypatch.context() as m:
        m.setattr(probe.sys, "platform", "linux")
        m.setattr(probe.sys, "argv", ["inventory.py", "lab-01", "-o", str(output)])
        m.setattr(probe.os, "major", lambda _: 1, raising=False)
        m.setattr(probe.os, "minor", lambda _: 2, raising=False)
        m.setattr(probe, "collect", lambda *_: load("before.json"))
        with pytest.raises(SystemExit) as exc:
            probe.main()
    assert exc.value.code == 2
    assert output.read_bytes() == b"keep"


def test_usb_reordering_and_ros1_boundary():
    target = DATA / "omni.json"
    before = DATA / "before.json"
    old = check_inventory(before, target)
    assert old.status == "blocked" and not old.candidate_topics
    assert "ros2_environment_required" in old.blockers
    current = check_inventory(DATA / "after.json", target, before)
    assert current.status == "review"
    assert len(current.changes) == 2
    assert current.changes[0].after.endswith("ttyACM1")
    assert "duplicate_serial_id:aaaa:1111" in current.notes
    assert "verify_odometry_source" in current.notes


def test_desktop_cli_and_contracts(capsys):
    validate("capture-target", load("differential.json"))
    args = [
        "device-check",
        str(DATA / "ipc.json"),
        "--target",
        str(DATA / "differential.json"),
        "--json",
    ]
    assert execute(args, McapReader()) == 0
    result = json.loads(capsys.readouterr().out)
    validate("inventory-check", result)
    assert result["status"] == "matched"
    assert set(result["candidate_topics"]) == set(load("differential.json")["topics"].values())
    args[1] = str(DATA / "before.json")
    assert execute(args, McapReader()) == 2
    assert json.loads(capsys.readouterr().out)["code"] == "device_mismatch"


@pytest.mark.parametrize("cause", ["ambiguous_type", "wrong_type", "no_publisher", "graph"])
def test_fail_closed(tmp_path, cause):
    payload = load("ipc.json")
    if cause == "ambiguous_type":
        payload["published"][0]["types"].append("geometry_msgs/msg/TwistStamped")
    elif cause == "wrong_type":
        payload["published"][0]["types"] = ["nav_msgs/msg/Odometry"]
    elif cause == "graph":
        payload.update(graph_status="timeout", published=[])
    else:
        payload["published"].pop(0)
    result = check_inventory(write(tmp_path, payload), DATA / "differential.json")
    assert result.status == "blocked" and not result.candidate_topics
    assert result.blockers[0].startswith(cause + ":")


def test_configuration_cannot_reuse_topic_or_inject_command(tmp_path):
    for change in ({"output": "/cart/intent"}, {"output": "/drive;bad"}):
        payload = load("omni.json")
        payload["topics"].update(change)
        with pytest.raises(InputError):
            check_inventory(DATA / "after.json", write(tmp_path, payload))


def test_changed_port_or_unmapped_stage_blocks_target(tmp_path):
    payload = load("omni.json")
    payload["serial_ports"]["base"]["port"] = "1-9"
    del payload["topics"]["output"]
    result = check_inventory(DATA / "after.json", write(tmp_path, payload))
    assert result.status == "blocked"
    assert set(result.blockers) == {"unmapped:output", "serial_mismatch:base:1-9"}


def test_other_motion_adapters_without_new_probe(tmp_path):
    payload = load("differential.json")
    payload["motion"]["kinematics"] = "ackermann"
    host = load("ipc.json")
    host["published"][2]["types"] = ["ackermann_msgs/msg/AckermannDriveStamped"]
    path = write(tmp_path, host)
    assert check_inventory(path, DATA / "differential.json").status == "blocked"
    target = tmp_path / "target.json"
    target.write_text(json.dumps(payload), encoding="utf-8")
    assert check_inventory(path, target).status == "matched"

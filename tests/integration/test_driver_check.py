"""No live hardware, middleware or model required for the workstation contract checks."""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import yaml
from jsonschema import Draft202012Validator

from edge import ros2_probe as probe
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.drivers import check_drivers
from nav2_triage.application.ports import InputError
from nav2_triage.interfaces.cli import execute

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples/drivers"
TARGET = ROOT / "examples/inventory/differential.json"
PROFILE = EXAMPLES / "ipc.json"
OBSERVED = EXAMPLES / "ipc-snapshot.json"


def read(path):
    return json.loads(path.read_bytes())


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_driver_cli_and_contracts(capsys):
    args = ["driver-check", str(OBSERVED), str(PROFILE), "--target", str(TARGET), "--json"]
    assert execute(args, McapReader()) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "matched"
    for name, data in (
        ("driver-check", result),
        ("driver-profile", read(PROFILE)),
        ("driver-snapshot", read(OBSERVED)),
    ):
        schema = read(ROOT / "contracts/v1" / f"{name}.schema.json")
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(data)


def test_optional_sensor_does_not_block_base():
    result = check_drivers(
        EXAMPLES / "mobile-snapshot.json",
        EXAMPLES / "mobile.json",
        ROOT / "examples/inventory/omni.json",
    )
    assert not result.blockers
    assert result.components[0].status == "matched"
    assert result.status == "review"
    assert result.notes == ("depth:blocked",)


@pytest.mark.parametrize(
    "change", ["unobserved", "absent", "multiple", "wrong_node", "wrong_type", "ambiguous_type"]
)
def test_endpoint_identity_and_direction(tmp_path, change):
    data = read(OBSERVED)
    topic = "/fleet/amr_02/drive"
    entry = data["topics"][topic][0]
    if change == "unobserved":
        del data["topics"][topic]
    elif change == "absent":
        entry["direction"] = "publisher"
    elif change == "wrong_node":
        entry["node"] = "/observer"
    elif change == "wrong_type":
        entry["message_type"] = "geometry_msgs/msg/Twist"
    else:
        other = entry.copy()
        if change == "ambiguous_type":
            other["message_type"] = "std_msgs/msg/String"
        data["topics"][topic].append(other)
    result = check_drivers(write(tmp_path / "snapshot.json", data), PROFILE)
    assert result.components[0].interfaces[0].status == change
    assert result.status == ("review" if change == "multiple" else "blocked")


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("domain_id", 0, "domain_mismatch"),
        ("ros_distro", "humble", "distribution_mismatch"),
        ("mcap_writer", None, "mcap_writer_unknown"),
        ("mcap_writer", False, "mcap_writer_missing"),
        ("packages", None, "chassis:blocked"),
        ("packages", {"diff_drive_controller": False}, "chassis:blocked"),
    ],
)
def test_missing_or_unknown_runtime(tmp_path, field, value, code):
    data = read(OBSERVED)
    data[field] = value
    result = check_drivers(write(tmp_path / "snapshot.json", data), PROFILE)
    assert result.status == "blocked" and code in result.blockers
    if field == "packages":
        assert bool(result.components[0].unknown_packages) == (value is None)


def test_unpinned_subscriber_could_be_a_recorder(tmp_path):
    profile = read(PROFILE)
    del profile["components"]["chassis"]["interfaces"][0]["node"]
    result = check_drivers(OBSERVED, write(tmp_path / "profile.json", profile), TARGET)
    assert result.status == "review"
    assert result.components[0].interfaces[0].status == "unverified_node"


def test_capture_alias_and_output(tmp_path):
    target = read(TARGET)
    target["topics"]["output"] = "/another/drive"
    out = write(tmp_path / "target.json", target)
    assert "capture_boundary:output" in check_drivers(OBSERVED, PROFILE, out).blockers
    with pytest.raises(InputError, match="alias"):
        check_drivers(OBSERVED, PROFILE, ROOT / "examples/inventory/omni.json")


def test_graph_whitelist_and_qos():
    alias, packages, topics = probe.request(PROFILE)
    assert alias == "amr-02" and packages == ["diff_drive_controller"]
    assert topics == ["/fleet/amr_02/drive", "/fleet/amr_02/odom"]
    node = Mock()
    node.get_publishers_info_by_topic.return_value = []
    node.get_subscriptions_info_by_topic.return_value = [
        SimpleNamespace(
            node_namespace="/fleet/amr_02",
            node_name="controller",
            topic_type="geometry_msgs/msg/TwistStamped",
            qos_profile=SimpleNamespace(
                reliability=SimpleNamespace(name="RELIABLE"),
                durability=SimpleNamespace(name="VOLATILE"),
            ),
        )
    ]
    graph = probe.discover(node, topics[:1])
    assert graph == {topics[0]: read(OBSERVED)["topics"][topics[0]]}
    node.get_publishers_info_by_topic.assert_called_once_with(topics[0])
    node.get_subscriptions_info_by_topic.assert_called_once_with(topics[0])


def test_no_ros1_discovery_no_overwrite(tmp_path):
    path = tmp_path / "probe.json"
    command = [sys.executable, str(Path(probe.__file__)), str(PROFILE), "-o", str(path)]
    env = dict(os.environ, ROS_VERSION="1", ROS_DISTRO="melodic")
    assert subprocess.run(command, env=env, check=False).returncode == 1
    result = check_drivers(path, PROFILE)
    assert "graph:not_ros2" in result.blockers
    original = path.read_bytes()
    assert subprocess.run(command, env=env, check=False).returncode == 2
    assert original == path.read_bytes()


def test_disallow_expressions_and_partial_graph(tmp_path):
    profile = read(PROFILE)
    profile["components"]["chassis"]["interfaces"][0]["topic"] = "/bad;topic"
    with pytest.raises(ValueError):
        probe.request(write(tmp_path / "bad.json", profile))
    with pytest.raises(InputError):
        check_drivers(OBSERVED, tmp_path / "bad.json")
    data = read(OBSERVED)
    data["graph_status"] = "timeout"
    with pytest.raises(InputError):
        check_drivers(write(tmp_path / "bad.json", data), PROFILE)


def test_compose_checks_do_not_mount_hardware_or_workspace():
    services = yaml.safe_load((ROOT / "compose.ros.yaml").read_text("utf-8"))["services"]
    assert set(services) == {"humble", "jazzy"}
    for service in services.values():
        assert service["network_mode"] == "none" and service["read_only"]
        assert not service.get("devices") and not service.get("privileged")
        for volume in service["volumes"]:
            source, _, mode = volume.split(":")
            assert mode == "ro" and (ROOT / source).is_file()

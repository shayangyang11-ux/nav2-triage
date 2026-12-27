"""Topology checks on endpoint metadata, never on live motion commands."""

import json
from itertools import pairwise
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from edge.ros2_probe import request
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.chain_check import check_chain
from nav2_triage.application.ports import InputError
from nav2_triage.domain.control_chain import CHAINS
from nav2_triage.interfaces.cli import execute
from scripts import check_ros_matrix

ROOT = Path(__file__).resolve().parents[2]
GRAPH = ROOT / "examples/graph"
TARGET = GRAPH / "target.json"
CONNECTED = GRAPH / "connected.json"


def read(path):
    return json.loads(path.read_bytes())


def save(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_probe_and_cli_contract(capsys):
    alias, packages, topics = request(TARGET)
    assert (alias, packages) == ("graph-demo", [])
    assert topics == sorted(read(CONNECTED)["topics"])
    for case, code in (("connected", 0), ("interrupted", 1)):
        args = ["chain-check", str(GRAPH / f"{case}.json"), str(TARGET), "--json"]
        assert execute(args, McapReader()) == code
        result = json.loads(capsys.readouterr().out)
        schema = read(ROOT / "contracts/v1/chain-check.schema.json")
        Draft202012Validator(schema).validate(result)
        if code:
            assert result["first_blocked_role"] == "smoothed"
            assert result["blockers"] == [
                "smoothed:incompatible_reliability",
                "output:wrong_subscriber",
            ]
    Draft202012Validator(read(ROOT / "contracts/v1/capture-target.schema.json")).validate(
        read(TARGET)
    )


@pytest.mark.parametrize("chain", CHAINS)
def test_declared_chain_order_and_independent_estimator(tmp_path, chain):
    target = read(TARGET)
    data = read(CONNECTED)
    nodes = target["control_nodes"]
    target["control_chain"] = list(chain)
    for role in set(nodes["publishers"]) - set(chain):
        del nodes["publishers"][role]
        del target["topics"][role]
    for first, second in pairwise(chain[:-1]):
        data["topics"][target["topics"][first]][1]["node"] = nodes["publishers"][second]
    check = check_chain(save(tmp_path / "new.json", data), save(tmp_path / "target.json", target))
    assert check.status == "matched"
    assert [link.role for link in check.control] == list(chain)
    assert check.control[-2].expected_subscriber == "/lab/base"
    assert check.control[-1].expected_publisher == "/lab/estimator"


@pytest.mark.parametrize(
    ("policy", "writer", "reader", "status"),
    [
        ("reliability", "BEST_EFFORT", "RELIABLE", "blocked"),
        ("reliability", "RELIABLE", "BEST_EFFORT", "matched"),
        ("durability", "TRANSIENT_LOCAL", "VOLATILE", "matched"),
        ("durability", "VOLATILE", "TRANSIENT_LOCAL", "blocked"),
        ("durability", "UNKNOWN", "VOLATILE", "review"),
        ("reliability", "SYSTEM_DEFAULT", "RELIABLE", "review"),
    ],
)
def test_requested_offered_qos(tmp_path, policy, writer, reader, status):
    data = read(CONNECTED)
    endpoints = data["topics"]["/lab/selected"]
    endpoints[0][policy] = writer
    endpoints[1][policy] = reader
    result = check_chain(save(tmp_path / "snap.json", data), TARGET)
    assert result.status == status
    assert result.first_blocked_role == ("arbiter" if status == "blocked" else None)


@pytest.mark.parametrize("cause", ["timeout", "domain", "navigation"])
def test_invalid_graph_and_context_never_blame_command_path(tmp_path, cause):
    data = read(CONNECTED)
    if cause == "timeout":
        data.update(graph_status="timeout", topics={})
    elif cause == "domain":
        data["domain_id"] = 42
    else:
        data["topics"]["/lab/navigate_to_pose/_action/status"] = []
    result = check_chain(save(tmp_path / "snap.json", data), TARGET)
    assert result.status == "blocked" and result.first_blocked_role is None
    assert bool(result.control) == (cause == "navigation")


def test_non_target_reader_cannot_hide_failure(tmp_path):
    data = read(CONNECTED)
    writers = data["topics"]["/lab/drive"]
    writers[0]["node"] = "/lab/another"
    writers[1]["node"] = "/lab/recorder"
    check = check_chain(save(tmp_path / "snap.json", data), TARGET)
    assert check.blockers == ("output:wrong_publisher", "output:wrong_subscriber")
    assert check.first_blocked_role == "output"


def test_ambiguous_and_missing_metadata(tmp_path):
    data = read(CONNECTED)
    topic = data["topics"]["/lab/nav"]
    topic.append(topic[0].copy())
    check = check_chain(save(tmp_path / "snap.json", data), TARGET)
    assert check.notes == ("upstream:multiple_publishers",)
    topic[2]["message_type"] = "geometry_msgs/msg/TwistStamped"
    del data["topics"]["/lab/odom"]
    check = check_chain(save(tmp_path / "snap.json", data), TARGET)
    assert check.blockers == ("upstream:ambiguous_type", "odometry:unobserved")


def test_incomplete_config_or_wrong_device(tmp_path):
    for key in ("absent", "extra", "device"):
        target = read(TARGET)
        if key == "absent":
            del target["control_nodes"]
        elif key == "extra":
            target["control_nodes"]["publishers"]["navigation"] = "/other"
        else:
            target["device"]["device_id"] = "another"
        with pytest.raises(InputError):
            check_chain(CONNECTED, save(tmp_path / "target.json", target))


def test_matrix_never_labels_fixtures_as_humble(tmp_path, monkeypatch):
    check_ros_matrix.verify(tmp_path, "offline", "connected")
    check_ros_matrix.verify(tmp_path, "offline", "interrupted")
    monkeypatch.setattr(check_ros_matrix, "capture", lambda *_: CONNECTED.read_bytes())
    with pytest.raises(ValueError, match="distribution"):
        check_ros_matrix.verify(tmp_path, "humble", "connected")

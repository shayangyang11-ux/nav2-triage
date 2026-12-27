"""D1 end-to-end handoff. No ROS runtime, secrets or live robot required."""

import ast
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from edge import collector_guard as guard
from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.collector import compile_task
from nav2_triage.application.inspect import inspect_incident, load_document
from nav2_triage.application.investigate import Investigator
from nav2_triage.application.ports import InputError
from nav2_triage.domain.capture import CapturePlan
from nav2_triage.domain.collector import CollectorPolicy, CollectorRequest, fingerprint
from nav2_triage.domain.drivers import DriverSnapshot
from nav2_triage.domain.inventory import CaptureTarget
from nav2_triage.interfaces.cli import execute

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "examples/collector"
INCIDENT = ROOT / "examples/investigation/stale.json"
NOW = 1700000000


def ingredients():
    return (
        load_document(SITE / "request.json", CollectorRequest),
        load_document(SITE / "target.json", CaptureTarget),
        load_document(SITE / "policy.json", CollectorPolicy),
    )


@pytest.fixture
def assignment():
    request, target, policy = ingredients()
    task = compile_task(request, target, policy)
    # Only topic names and types come from the public MCAP. Endpoint data are synthetic.
    endpoints = {}
    for item in inspect_incident(INCIDENT, McapReader()).channels:
        role = next(key for key, value in target.topics.items() if value == item.topic)
        endpoints[item.topic] = [
            {
                "node": task.expected_publishers.get(role, "/demo/sensor"),
                "direction": "publisher",
                "message_type": item.message_type,
                "reliability": "RELIABLE",
                "durability": "VOLATILE",
            }
        ]
    snapshot = {
        "schema_version": "driver-snapshot/v1",
        "device_id": task.device_id,
        "observed_unix_s": NOW,
        "ros_version": "2",
        "ros_distro": "humble",
        "domain_id": 25,
        "packages": {},
        "graph_status": "observed",
        "topics": endpoints,
        "mcap_writer": True,
    }
    DriverSnapshot.model_validate_json(json.dumps(snapshot))
    return task.model_dump(mode="json"), policy.model_dump(mode="json"), snapshot, fingerprint(task)


def test_real_plan_handoff(tmp_path, capsys, assignment):
    ast.parse(Path(guard.__file__).read_text("utf-8"), feature_version=(3, 10))
    reader = McapReader()
    assert (
        execute(
            ["capture-plan", str(INCIDENT), "--json"], reader, Investigator(reader, ScriptedModel())
        )
        == 0
    )
    plan = tmp_path / "plan.json"
    plan.write_text(capsys.readouterr().out, encoding="utf-8")
    output = tmp_path / "task.json"
    args = [
        "collector-prepare",
        str(SITE / "request.json"),
        str(SITE / "target.json"),
        "--policy",
        str(SITE / "policy.json"),
        "--plan",
        str(plan),
        "-o",
        str(output),
        "--json",
    ]
    assert execute(args, reader) == 0
    receipt = json.loads(capsys.readouterr().out)
    task = guard.read(output)
    assert task["follow_up"]["run_id"] == guard.read(plan)["run_id"]
    assert task["duration_s"] == 45 and "instruction" not in task and "window" not in task
    assert len(task["channels"]) == 6
    assert "/rosout" not in output.read_text("utf-8")
    _, policy, snapshot, _ = assignment
    assert guard.assess(task, policy, snapshot, receipt["task_sha256"], NOW)["status"] == "eligible"
    for kind, doc in (
        ("task", task),
        ("policy", policy),
        ("request", guard.read(SITE / "request.json")),
    ):
        schema = guard.read(ROOT / "contracts/v1" / f"collector-{kind}.schema.json")
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(doc)
    assert execute(args, reader) == 2
    assert json.loads(capsys.readouterr().out)["code"] == "output_exists"
    assert guard.read(output) == task
    previous = load_document(plan, CapturePlan)
    request, target, site = ingredients()
    # A suggested topic cannot silently add roles, even if the plan is syntactically valid.
    extra = previous.streams[0].model_copy(update={"topic": "/demo/other"})
    with pytest.raises(InputError, match="exact requested"):
        compile_task(request, target, site, previous.model_copy(update={"streams": (extra,)}))


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("device_id", "another", "device_mismatch"),
        ("duration_s", 181, "over_budget"),
        ("max_bytes", 536870913, "over_budget"),
        ("roles", ["output", "odometry"], "incomplete_chain"),
        ("roles", ["upstream", "smoothed", "output", "odometry", "rosout"], "topic_denied"),
    ],
)
def test_denied_requests_never_create_task(tmp_path, field, value, code):
    doc = guard.read(SITE / "request.json")
    doc[field] = value
    path = tmp_path / "request.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    _, target, site = ingredients()
    with pytest.raises(InputError) as error:
        compile_task(load_document(path, CollectorRequest), target, site)
    assert error.value.code == code


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("operation", "publish", "operation_denied"),
        ("output", "anywhere", "invalid_fields"),
        ("duration_s", True, "duration_denied"),
        ("max_bytes", 2**40, "bytes_denied"),
        ("domain_id", 0, "domain_mismatch"),
        ("storage", "sqlite3", "operation_denied"),
    ],
)
def test_local_policy_still_applies_with_new_digest(assignment, field, value, reason):
    task, policy, snapshot, _ = assignment
    task[field] = value
    with pytest.raises(guard.Denied, match=reason):
        guard.assess(task, policy, snapshot, guard.digest(task), NOW)


def test_channel_and_receipt_integrity(assignment):
    task, policy, snapshot, receipt = assignment
    task["duration_s"] -= 1
    with pytest.raises(guard.Denied, match="task_changed"):
        guard.assess(task, policy, snapshot, receipt, NOW)
    task["channels"][0]["topic"] = "/other"
    with pytest.raises(guard.Denied, match="channel_denied"):
        guard.assess(task, policy, snapshot, guard.digest(task), NOW)
    task["channels"][0]["topic"] = "/.*"
    with pytest.raises(guard.Denied, match="invalid_topic"):
        guard.assess(task, policy, snapshot, guard.digest(task), NOW)


def test_replaced_site_policy_and_stale_snapshot(assignment):
    task, policy, snapshot, receipt = assignment
    assert guard.assess(*assignment, NOW + 120)["status"] == "eligible"
    with pytest.raises(guard.Denied, match="stale_snapshot"):
        guard.assess(*assignment, NOW + 121)
    with pytest.raises(guard.Denied, match="invalid_snapshot_time"):
        guard.assess(*assignment, NOW - 1)
    policy["policy_id"] = "different-version"
    with pytest.raises(guard.Denied, match="policy_changed"):
        guard.assess(task, policy, snapshot, receipt, NOW)


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("ros_version", "1", "ros_environment"),
        ("ros_distro", "unknown", "ros_environment"),
        ("domain_id", True, "snapshot_domain"),
        ("device_id", "other", "snapshot_device"),
        ("graph_status", "failed", "graph_unavailable"),
        ("mcap_writer", None, "writer_unverified"),
    ],
)
def test_environment_binding(assignment, field, value, reason):
    assignment[2][field] = value
    with pytest.raises(guard.Denied, match=reason):
        guard.assess(*assignment, NOW)


def test_observed_absence_and_type_conflict(assignment):
    graph = assignment[2]["topics"]
    output = graph["/demo/cmd_vel"]
    output[0]["node"] = "/another"
    assert guard.assess(*assignment, NOW)["notes"] == ["wrong_publisher:output"]
    output[0]["message_type"] = "std_msgs/msg/String"
    with pytest.raises(guard.Denied, match="type_conflict:output"):
        guard.assess(*assignment, NOW)
    output.clear()
    assert guard.assess(*assignment, NOW)["status"] == "review"
    del graph["/demo/cmd_vel"]
    with pytest.raises(guard.Denied, match="unobserved:output"):
        guard.assess(*assignment, NOW)


def test_guard_rejects_duplicate_keys_and_oversized_input(tmp_path):
    path = tmp_path / "raw.json"
    for raw in (b'{"a":0,"a":1}', b'{"v":NaN}', b" " * 65537):
        path.write_bytes(raw)
        with pytest.raises(guard.Denied):
            guard.read(path)

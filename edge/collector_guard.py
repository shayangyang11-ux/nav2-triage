#!/usr/bin/env python3
"""Independent admission check. Uses only the standard library and never starts a recorder."""

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

LIMIT = 65536
ALIAS = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}"
DIGEST = r"[0-9a-f]{64}"
TOPIC = r"/[A-Za-z_][A-Za-z0-9_]*(?:/[A-Za-z_][A-Za-z0-9_]*)*"
MESSAGE = r"[A-Za-z][A-Za-z0-9_]*/msg/[A-Za-z][A-Za-z0-9_]*"
ROLES = frozenset(
    "upstream smoothed arbiter output odometry navigation monitor observation tf tf_static rosout".split()
)


class Denied(ValueError):
    """A stable reason code, never a reflection of a file's contents."""


def require(ok, reason):
    if not ok:
        raise Denied(reason)


def unique(items):
    result = dict(items)
    require(len(items) == len(result), "duplicate_key")
    return result


def invalid_number(_):
    raise Denied("invalid_number")


def read(path):
    with path.open("rb") as stream:
        raw = stream.read(LIMIT + 1)
    require(len(raw) <= LIMIT, "oversize")
    return json.loads(
        raw.decode("utf-8-sig"), object_pairs_hook=unique, parse_constant=invalid_number
    )


def digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def matches(value, pattern):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def number(value, low, high):
    return type(value) is int and low <= value <= high


def shape(value, fields):
    require(isinstance(value, dict) and value.keys() == set(fields.split()), "invalid_fields")


def channels(items):
    require(isinstance(items, list) and 1 <= len(items) <= len(ROLES), "invalid_channel_count")
    roles = set()
    names = set()
    for item in items:
        shape(item, "role topic message_type")
        role, topic, message = item["role"], item["topic"], item["message_type"]
        require(isinstance(role, str) and role in ROLES and role not in roles, "invalid_role")
        require(matches(topic, TOPIC) and len(topic) <= 512 and topic not in names, "invalid_topic")
        require(matches(message, MESSAGE) and len(message) <= 256, "invalid_type")
        roles.add(role)
        names.add(topic)


def verify_policy(policy):
    shape(
        policy,
        "schema_version policy_id device_id domain_id distributions max_snapshot_age_s max_duration_s max_bytes allow",
    )
    require(policy["schema_version"] == "collector-policy/v1", "policy_version")
    require(matches(policy["policy_id"], ALIAS), "invalid_id")
    require(matches(policy["device_id"], ALIAS), "device_mismatch")
    require(number(policy["domain_id"], 0, 2**32 - 1), "domain_mismatch")
    distros = policy["distributions"]
    require(
        isinstance(distros, list)
        and 1 <= len(distros) <= 16
        and all(matches(d, "[a-z][a-z0-9_]{0,63}") for d in distros)
        and len(set(distros)) == len(distros),
        "invalid_distributions",
    )
    require(number(policy["max_snapshot_age_s"], 1, 86400), "invalid_max_age")
    require(number(policy["max_duration_s"], 1, 86400), "duration_denied")
    require(number(policy["max_bytes"], 1, 2**63 - 1), "bytes_denied")
    channels(policy["allow"])


def verify_assignment(task, policy, expected):
    """Policy is provisioned locally. A digest correlates the handoff, not the operator."""
    verify_policy(policy)
    shape(
        task,
        "schema_version operation storage task_id device_id domain_id policy_sha256 target_sha256 duration_s max_bytes channels expected_publishers follow_up",
    )
    require(task["schema_version"] == "collector-task/v1", "task_version")
    require(task["operation"] == "subscribe_only" and task["storage"] == "mcap", "operation_denied")
    require(matches(task["task_id"], ALIAS), "invalid_id")
    require(
        task["device_id"] == policy["device_id"],
        "device_mismatch",
    )
    require(
        type(task["domain_id"]) is int and task["domain_id"] == policy["domain_id"],
        "domain_mismatch",
    )
    require(matches(task["target_sha256"], DIGEST), "invalid_target_digest")
    require(
        number(task["duration_s"], 1, policy["max_duration_s"]),
        "duration_denied",
    )
    require(
        number(task["max_bytes"], 1, policy["max_bytes"]),
        "bytes_denied",
    )
    channels(task["channels"])
    require(all(item in policy["allow"] for item in task["channels"]), "channel_denied")
    requested = {item["role"] for item in task["channels"]}
    require({"upstream", "output", "odometry"} <= requested, "missing_motion_roles")
    nodes = task["expected_publishers"]
    require(
        isinstance(nodes, dict)
        and nodes.keys() <= requested
        and all(matches(node, TOPIC) and len(node) <= 512 for node in nodes.values()),
        "invalid_publishers",
    )
    follow = task["follow_up"]
    if follow is not None:
        shape(follow, "run_id plan_sha256 include_startup")
        require(
            matches(follow["run_id"], "[0-9a-f]{32}")
            and matches(follow["plan_sha256"], DIGEST)
            and type(follow["include_startup"]) is bool,
            "invalid_follow_up",
        )
    require(task["policy_sha256"] == digest(policy), "policy_changed")
    require(matches(expected, DIGEST) and expected == digest(task), "task_changed")


def assess(task, policy, snapshot, expected, now):
    verify_assignment(task, policy, expected)
    require(
        isinstance(snapshot, dict) and snapshot.get("schema_version") == "driver-snapshot/v1",
        "snapshot_version",
    )
    require(snapshot.get("device_id") == task["device_id"], "snapshot_device")
    require(
        type(snapshot.get("domain_id")) is int and snapshot["domain_id"] == policy["domain_id"],
        "snapshot_domain",
    )
    require(
        snapshot.get("ros_version") == "2"
        and snapshot.get("ros_distro") in policy["distributions"],
        "ros_environment",
    )
    require(snapshot.get("graph_status") == "observed", "graph_unavailable")
    require(snapshot.get("mcap_writer") is True, "writer_unverified")
    stamp = snapshot.get("observed_unix_s")
    require(number(stamp, 0, now), "invalid_snapshot_time")
    require(now - stamp <= policy["max_snapshot_age_s"], "stale_snapshot")
    topics = snapshot.get("topics")
    require(isinstance(topics, dict) and len(topics) <= 64, "invalid_graph")
    notes = []
    for item in task["channels"]:
        role = item["role"]
        entries = topics.get(item["topic"])
        require(isinstance(entries, list), "unobserved:" + role)
        publishers = []
        for entry in entries:
            require(
                isinstance(entry, dict) and entry.get("direction") in ("publisher", "subscriber"),
                "invalid_endpoint",
            )
            require(entry.get("message_type") == item["message_type"], "type_conflict:" + role)
            if entry["direction"] == "publisher":
                publishers.append(entry.get("node"))
        if not publishers:
            notes.append("no_publisher:" + role)
        elif any(not matches(node, TOPIC) for node in publishers):
            notes.append("unknown_publisher:" + role)
        elif (
            role in task["expected_publishers"]
            and task["expected_publishers"][role] not in publishers
        ):
            notes.append("wrong_publisher:" + role)
        elif len(publishers) > 1 and role not in ("tf", "tf_static", "rosout"):
            notes.append("multiple_publishers:" + role)
    return {
        "status": "review" if notes else "eligible",
        "task_sha256": expected,
        "snapshot_sha256": digest(snapshot),
        "valid_until_unix_s": stamp + policy["max_snapshot_age_s"],
        "notes": notes,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", type=Path)
    parser.add_argument("--policy", required=True, type=Path, help="Trusted local site policy")
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--task-sha256", required=True, help="Digest from workstation receipt")
    args = parser.parse_args()
    try:
        task, policy, snapshot = read(args.task), read(args.policy), read(args.snapshot)
        result = assess(task, policy, snapshot, args.task_sha256, int(time.time()))
    except Denied as exc:
        result = {"status": "blocked", "reason": str(exc)}
    except (ValueError, OSError, RecursionError):
        result = {"status": "blocked", "reason": "invalid_input"}
    print(json.dumps(result, sort_keys=True))
    return {"eligible": 0, "review": 1, "blocked": 2}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Read a bounded selection of Nav2 monitor parameters. Requires a sourced ROS 2 shell."""

import argparse
import json
import multiprocessing
import os
import re
import sys
import time
from decimal import Decimal
from pathlib import Path

LIMIT = 65536
GROUPS = ("observation_sources", "polygons")
NODE = (
    "source_timeout",
    "transform_tolerance",
    "base_frame_id",
    "state_topic",
    "cmd_vel_in_topic",
    "cmd_vel_out_topic",
    "base_shift_correction",
    "odom_frame_id",
)
SOURCE = ("type", "topic", "enabled", "source_timeout")
ZONE = ("type", "action_type", "enabled")


def names(groups):
    result = [*GROUPS, *NODE]
    seen = set()
    for group, limit, fields in zip(GROUPS, (32, 64), (SOURCE, ZONE), strict=True):
        items = groups[group]
        if not isinstance(items, list) or len(items) > limit:
            raise ValueError("Invalid or missing parameter group")
        for item in items:
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,95}", item) or item in seen:
                raise ValueError("Ambiguous source or zone name")
            seen.add(item)
            result.extend(item + "." + field for field in fields)
    return result


def decode(key, value, types):
    if value.type == types.PARAMETER_NOT_SET:
        return None
    expected = types.PARAMETER_STRING
    if key in GROUPS:
        expected = types.PARAMETER_STRING_ARRAY
    elif key.endswith(".enabled") or key == "base_shift_correction":
        expected = types.PARAMETER_BOOL
    elif key in ("source_timeout", "transform_tolerance") or key.endswith(".source_timeout"):
        expected = types.PARAMETER_DOUBLE
    if value.type != expected:
        raise ValueError("Unexpected parameter type")
    if value.type == types.PARAMETER_BOOL:
        return value.bool_value
    if value.type == types.PARAMETER_STRING:
        return value.string_value
    if value.type == types.PARAMETER_STRING_ARRAY:
        return list(value.string_array_value)
    if value.type == types.PARAMETER_DOUBLE:
        seconds = Decimal(str(value.double_value))
        if not seconds.is_finite() or not 0 <= seconds * 10**9 < 2**63:
            raise ValueError("Invalid duration")
        if seconds * 10**9 != int(seconds * 10**9):
            raise ValueError("Sub-nanosecond precision is unsupported")
        return format(seconds.normalize(), "f") if seconds else "0"
    raise ValueError("Unsupported parameter type")


def observe(fetch, check_unique):
    check_unique()
    started = time.time_ns()
    groups = fetch(list(GROUPS))
    keys = names(groups)
    first = fetch(keys)
    second = fetch(keys)
    finished = time.time_ns()
    check_unique()
    if finished < started or first != second or any(first[k] != groups[k] for k in GROUPS):
        raise ValueError("Inconsistent samples or system clock")
    return {"start_unix_ns": str(started), "end_unix_ns": str(finished), "values": first}


def read_node(node, target):
    import rclpy
    from rcl_interfaces.msg import ParameterType
    from rcl_interfaces.srv import GetParameters

    client = node.create_client(GetParameters, target + "/get_parameters")
    if not client.wait_for_service(timeout_sec=4):
        raise ValueError("Parameter service unavailable")
    time.sleep(0.5)

    def check_unique():
        graph = node.get_node_names_and_namespaces()
        if sum(ns.rstrip("/") + "/" + name == target for name, ns in graph) != 1:
            raise ValueError("Expected one visible node with the requested full name")

    def fetch(keys):
        future = client.call_async(GetParameters.Request(names=keys))
        rclpy.spin_until_future_complete(node, future, timeout_sec=2)
        if not future.done():
            raise ValueError("Read timed out")
        response = future.result()
        if response is None or len(response.values) != len(keys):
            raise ValueError("Incomplete response")
        return {k: decode(k, v, ParameterType) for k, v in zip(keys, response.values, strict=True)}

    return dict(observe(fetch, check_unique), domain_id=node.context.get_domain_id())


def worker(pipe, target):
    os.dup2(2, 1)
    try:
        import rclpy

        rclpy.init(args=[])
        try:
            node = rclpy.create_node(
                "nt_monitor_probe_" + str(os.getpid()),
                enable_rosout=False,
                use_global_arguments=False,
                start_parameter_services=False,
            )
            try:
                data = read_node(node, target)
            finally:
                node.destroy_node()
        finally:
            rclpy.shutdown()
        if len(json.dumps(data)) > LIMIT:
            raise ValueError("Response too large")
        pipe.send(data)
    except (ImportError, RuntimeError, ValueError) as exc:
        print(f"Read failed: {exc}", file=sys.stderr)
    finally:
        pipe.close()


def bounded_read(target):
    ctx = multiprocessing.get_context("spawn")
    receive, send = ctx.Pipe(duplex=False)
    process = ctx.Process(target=worker, args=(send, target))
    process.start()
    send.close()
    try:
        if not receive.poll(15):
            raise ValueError("Probe timed out")
        return receive.recv()
    finally:
        receive.close()
        process.join(1)
        if process.is_alive():
            process.kill()
            process.join(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node", required=True)
    parser.add_argument("--device-id", required=True)
    parser.add_argument("--software-version", help="Operator-declared deployment version")
    parser.add_argument("--deployment-commit", help="Operator-declared full bringup commit ID")
    parser.add_argument("-o", "--output", required=True, type=Path)
    args = parser.parse_args()
    if (
        len(args.node) > 256
        or not re.fullmatch(r"(/[A-Za-z_][A-Za-z0-9_]*)+", args.node)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", args.device_id)
        or (
            args.software_version is not None
            and not re.fullmatch(r"[a-zA-Z0-9_.+/-]{1,96}", args.software_version)
        )
        or (
            args.deployment_commit is not None
            and not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", args.deployment_commit)
        )
    ):
        parser.error("Invalid node, device ID or deployment declaration")
    if os.getenv("ROS_VERSION") != "2" or os.getenv("ROS_DISTRO") != "jazzy":
        parser.error("Source the ROS 2 Jazzy environment first")
    if args.output.exists():
        parser.error("Choose a new output file")
    try:
        data = bounded_read(args.node)
        data.update(
            schema_version="monitor-readback/v1",
            node=args.node,
            device_id=args.device_id,
            ros_distro="jazzy",
            software_version=args.software_version,
            deployment_commit=args.deployment_commit,
        )
        blob = (json.dumps(data, sort_keys=True, indent=2) + "\n").encode("ascii")
        if len(blob) > LIMIT:
            raise ValueError("Response too large")
        with args.output.open("xb") as stream:
            stream.write(blob)
    except (ValueError, EOFError, OSError):
        parser.error("Could not acquire a stable snapshot or create the output file")


if __name__ == "__main__":
    main()

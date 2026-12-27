#!/usr/bin/env python3
"""Read ROS 2 graph metadata for the named interfaces only. Run in a sourced ROS shell."""

import argparse
import json
import multiprocessing
import os
import re
import sys
import time
from pathlib import Path

LIMIT = 65536
TOPIC = r"/[A-Za-z_][A-Za-z0-9_]*(?:/[A-Za-z_][A-Za-z0-9_]*)*"


def unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate keys")
    return result


def request(path):
    # Never interpret a profile as code, command arguments, paths or module names.
    with path.open("rb") as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("profile too large")
    doc = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique)
    if doc["schema_version"] == "driver-profile/v1":
        alias = doc["device_id"]
        components = doc["components"].values()
        packages = sorted({p for c in components for p in c.get("packages", [])})
        topics = sorted({i["topic"] for c in components for i in c["interfaces"]})
    elif doc["schema_version"] == "capture-target/v1":
        alias = doc["device"]["device_id"]
        packages = []
        topics = sorted(set(doc["topics"].values()))
    else:
        raise ValueError("unsupported version")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", alias):
        raise ValueError("invalid alias")
    if len(packages) > 128 or any(
        not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,127}", p) for p in packages
    ):
        raise ValueError("invalid package selection")
    if not 1 <= len(topics) <= 64 or any(
        len(t) > 512 or not re.fullmatch(TOPIC, t) for t in topics
    ):
        raise ValueError("invalid topic selection")
    return alias, packages, topics


def endpoint(info, direction):
    node = info.node_namespace.rstrip("/") + "/" + info.node_name
    return {
        "node": node if re.fullmatch(TOPIC, node) and len(node) <= 512 else None,
        "message_type": info.topic_type,
        "direction": direction,
        "reliability": info.qos_profile.reliability.name,
        "durability": info.qos_profile.durability.name,
    }


def discover(node, topics):
    result = {}
    for topic in topics:
        entries = []
        for direction, lookup in (
            ("publisher", node.get_publishers_info_by_topic),
            ("subscriber", node.get_subscriptions_info_by_topic),
        ):
            for info in lookup(topic):
                entries.append(endpoint(info, direction))
        result[topic] = sorted(
            entries, key=lambda e: (e["direction"], e["node"] or "", e["message_type"])
        )
    return result


def runtime(packages):
    facts = {"packages": None, "mcap_writer": None}
    try:
        from ament_index_python.packages import get_packages_with_prefixes

        index = get_packages_with_prefixes()
        facts["packages"] = {name: name in index for name in packages}
    except Exception:
        pass  # An unreadable index is different from an absent package.
    try:
        from rosbag2_py import get_registered_writers

        facts["mcap_writer"] = "mcap" in get_registered_writers()
    except Exception:
        pass  # The recorder may be deployed separately from the drivers.
    return facts


def worker(pipe, packages, topics):
    # Native ROS libraries can print to stdout. Reserve the parent's stdout for JSON.
    os.dup2(2, 1)
    facts = runtime(packages)
    try:
        import rclpy

        rclpy.init(args=[])
        try:
            node = rclpy.create_node(
                "nav2_triage_probe_" + str(os.getpid()),
                use_global_arguments=False,
                enable_rosout=False,
                start_parameter_services=False,
            )
            try:
                facts["domain_id"] = node.context.get_domain_id()
                time.sleep(2.0)
                observed = discover(node, topics)
            finally:
                node.destroy_node()
        finally:
            rclpy.shutdown()
        if len(json.dumps(observed)) > LIMIT:
            facts["graph_status"] = "too_large"
        else:
            facts.update(graph_status="observed", topics=observed)
    except ImportError:
        facts["graph_status"] = "unavailable"
    except Exception:
        facts["graph_status"] = "failed"
    pipe.send(facts)
    pipe.close()


def bounded_discovery(packages, topics):
    ctx = multiprocessing.get_context("spawn")
    receive, send = ctx.Pipe(duplex=False)
    process = ctx.Process(target=worker, args=(send, packages, topics))
    process.start()
    send.close()
    try:
        if not receive.poll(12):
            return {"graph_status": "timeout"}
        return receive.recv()
    except EOFError:
        return {"graph_status": "failed"}
    finally:
        receive.close()
        process.join(0.5)
        if process.is_alive():
            process.kill()
            process.join(1)


def snapshot(alias, packages, topics, env):
    version = env.get("ROS_VERSION")
    distro = env.get("ROS_DISTRO", "")
    result = {
        "schema_version": "driver-snapshot/v1",
        "device_id": alias,
        "observed_unix_s": int(time.time()),
        "ros_version": version if version in ("1", "2") else None,
        "ros_distro": distro if re.fullmatch("[a-z][a-z0-9_]{0,63}", distro) else None,
        "domain_id": None,
        "packages": None,
        "mcap_writer": None,
        "graph_status": "not_ros2",
        "topics": {},
    }
    if version == "2":
        result.update(bounded_discovery(packages, topics))
    if len(json.dumps(result)) >= LIMIT:
        result.update(graph_status="too_large", topics={})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    parser.add_argument("-o", "--output", type=Path)
    args = parser.parse_args()
    try:
        selection = request(args.profile)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        parser.error("Invalid driver profile or selection")
    if args.output and args.output.exists():
        parser.error("Output already exists")
    try:
        result = snapshot(*selection, os.environ)
        data = json.dumps(result, sort_keys=True) + "\n"
        if args.output:
            with args.output.open("xb") as stream:
                stream.write(data.encode("ascii"))
        else:
            sys.stdout.write(data)
    except OSError:
        parser.error("Cannot start probe or create output")
    return 0 if result["graph_status"] == "observed" else 1


if __name__ == "__main__":
    sys.exit(main())

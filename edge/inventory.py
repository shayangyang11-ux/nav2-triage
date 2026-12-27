#!/usr/bin/env python3
"""Copy this one file to a Linux host. Python 3.6+, no project or ROS imports."""

import argparse
import json
import os
import platform
import re
import selectors
import subprocess
import sys
import time
from pathlib import Path

DEVICE_ID = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}"
USB_PORT = r"[0-9]+-[0-9]+(?:\.[0-9]+)*"
TTY = r"tty[A-Za-z0-9_.-]{1,48}"
TOPIC = r"/[a-zA-Z_][a-zA-Z0-9_]*(?:/[a-zA-Z_][a-zA-Z0-9_]*)*"
ROS_NAME = r"[a-z][a-z0-9_]{0,63}"
TYPE = r"[A-Za-z][A-Za-z0-9_]*/(?:msg/|action/|srv/)?[A-Za-z][A-Za-z0-9_]*"
MAX_BYTES = 65536


def read(path, limit=4096):
    try:
        with path.open("rb") as stream:
            return stream.read(limit).decode("utf-8", errors="replace").strip("\0\n ")
    except OSError:
        return ""


def label(value):
    return "".join(c if c.isprintable() else " " for c in value)[:128] or None


def root_storage(root, device):
    """Follow the mounted major:minor to its parent disk, never guess by mmc number."""
    link = root / "sys/dev/block" / device
    try:
        block = link.resolve(strict=True)
    except (OSError, RuntimeError):
        return None, "unknown"
    disk = block.parent if (block / "partition").exists() else block
    medium = read(disk / "device/type")
    return label(block.name), medium if medium in ("MMC", "SD") else "unknown"


def usb_devices(root):
    ports = {}
    parents = {}
    for entry in sorted((root / "sys/bus/usb/devices").glob("*")):
        if not re.fullmatch(USB_PORT, entry.name):
            continue
        ids = (read(entry / "idVendor") + ":" + read(entry / "idProduct")).lower()
        if re.fullmatch("[0-9a-f]{4}:[0-9a-f]{4}", ids):
            ports[entry.name] = {"port": entry.name, "usb_id": ids, "ttys": []}
            parents[entry.resolve()] = entry.name
    for entry in sorted((root / "sys/class/tty").glob("tty*")):
        if not re.fullmatch(TTY, entry.name):
            continue
        try:
            path = (entry / "device").resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        for parent in (path, *path.parents):
            if parent in parents:
                ports[parents[parent]]["ttys"].append(entry.name)
                break
    return list(ports.values())


def published(text):
    """Parse verbose ROS CLI output. Fail closed on unfamiliar formats."""
    if not text.strip():
        return []
    before, header, _ = text.partition("Subscribed topics:")
    if not header or not before.strip().startswith("Published topics:"):
        raise ValueError("unrecognized topic list")
    result = []
    seen = set()
    for line in before.strip().splitlines()[1:]:
        if not line.strip():
            continue
        match = re.fullmatch(r"\s*\*\s+(\S+)\s+\[([^\]]+)\]\s+(\d+) publishers?\s*", line)
        if not match:
            raise ValueError("unrecognized topic")
        topic, names, count = match.groups()
        types = sorted(set(s.strip() for s in names.split(",")))
        if (
            topic in seen
            or not re.fullmatch(TOPIC, topic)
            or any(not re.fullmatch(TYPE, name) for name in types)
            or not int(count)
        ):
            raise ValueError("invalid publisher")
        seen.add(topic)
        result.append({"topic": topic, "types": types, "publishers": int(count)})
    return sorted(result, key=lambda row: row["topic"])


def graph_output(process, limit=1024 * 1024, timeout=12):
    """Bound the pipe while reading it, including discovery when no topics are found."""
    deadline = time.monotonic() + timeout
    data = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                process.kill()
                return "timeout", []
            part = os.read(process.stdout.fileno(), 16384)
            if not part:
                break
            data.extend(part)
            if len(data) > limit:
                process.kill()
                return "too_large", []
    try:
        if process.wait(timeout=max(0, deadline - time.monotonic())):
            return "unavailable", []
    except subprocess.TimeoutExpired:
        process.kill()
        return "timeout", []
    return "observed", published(data.decode("utf-8"))


def graph(version):
    commands = {
        "1": ["rostopic", "list", "-v"],
        "2": ["ros2", "topic", "list", "-v", "--include-hidden-topics", "--no-daemon"],
    }
    if version not in commands:
        return "unknown_environment", []
    try:
        with subprocess.Popen(
            commands[version],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        ) as process:
            try:
                return graph_output(process)
            finally:
                if process.poll() is None:
                    process.kill()
    except OSError:
        return "unavailable", []
    except ValueError:
        return "unrecognized", []


def collect(root, device, device_id, env, with_graph):
    release = read(root / "etc/os-release")
    os_name = next(
        (s[12:].strip('"') for s in release.splitlines() if s.startswith("PRETTY_NAME=")), ""
    )
    memory = re.search(r"^MemTotal:\s+(\d+) kB", read(root / "proc/meminfo"), re.M)
    block, medium = root_storage(root, device)
    board = read(root / "proc/device-tree/model") or read(root / "sys/class/dmi/id/product_name")
    installed = sorted(
        p.name
        for p in (root / "opt/ros").glob("*")
        if p.is_dir() and re.fullmatch(ROS_NAME, p.name)
    )
    version = env.get("ROS_VERSION")
    distro = env.get("ROS_DISTRO", "")
    status, topics = graph(version) if with_graph else ("not_requested", [])
    return {
        "schema_version": "host-inventory/v1",
        "device_id": device_id,
        "observed_unix_s": int(time.time()),
        "board": label(board),
        "architecture": label(platform.machine()),
        "os": label(os_name),
        "memory_mib": int(memory.group(1)) // 1024 if memory else None,
        "root_device": block,
        "root_medium": medium,
        "usb": usb_devices(root),
        "ros_installations": installed,
        "ros_version": version if version in ("1", "2") else None,
        "ros_distro": distro if re.fullmatch(ROS_NAME, distro) else None,
        "graph_status": status,
        "published": topics,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("device_id", help="Local alias, e.g. lab-01")
    parser.add_argument("-o", "--output", type=Path, help="Create new JSON, never overwrite")
    parser.add_argument("--graph", action="store_true", help="Query ROS publisher metadata")
    args = parser.parse_args()
    if not re.fullmatch(DEVICE_ID, args.device_id):
        parser.error("Use a short ASCII identifier without spaces")
    if sys.platform != "linux":
        parser.error("Run on the Linux device")
    dev = os.stat("/").st_dev
    try:
        data = collect(
            Path("/"), f"{os.major(dev)}:{os.minor(dev)}", args.device_id, os.environ, args.graph
        )
        raw = json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n"
        if len(raw) > MAX_BYTES:
            parser.error("Snapshot exceeds 64 KiB. Retry without --graph")
        if args.output:
            with args.output.open("xb") as stream:
                stream.write(raw.encode("ascii"))
        else:
            sys.stdout.write(raw)
    except FileExistsError:
        parser.error("Output already exists. Choose a new filename")
    except OSError:
        parser.error("Cannot read host inventory or write output")


if __name__ == "__main__":
    main()

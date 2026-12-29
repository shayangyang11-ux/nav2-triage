"""Compile pinned sources and capture live ROS messages under Ubuntu 24.04."""

import argparse
import json
import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path
from xml.etree import ElementTree

from scripts.smoother_bench.protocol import ARMS, FILES, REVISIONS, digest, stage_sources

BASE = Path(__file__).resolve().parent
CODE = ("launch.sh", "worker.py", "protocol.py", "CMakeLists.txt", "capture.py")


def run(output: Path, cache: Path | None):
    if os.geteuid() == 0 or platform.freedesktop_os_release().get("VERSION_ID") != "24.04":
        raise RuntimeError("Use an unprivileged Ubuntu 24.04 account")
    output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="smoother-", dir="/tmp") as tmp:
        stage = Path(tmp)
        stage_sources(stage, cache)
        for name in CODE:
            shutil.copyfile(BASE / name, stage / name)
        for version in REVISIONS:
            shutil.copyfile(stage / "CMakeLists.txt", stage / version / "CMakeLists.txt")
        with (output / "capture.log").open("xb") as log:
            subprocess.run(
                [
                    "timeout",
                    "-k",
                    "3",
                    "180",
                    "unshare",
                    "-Urnipf",
                    "--kill-child",
                    "--mount-proc",
                    "prlimit",
                    "--as=8589934592",
                    "--cpu=100",
                    "--core=0",
                    "--fsize=67108864",
                    "--",
                    "bash",
                    "launch.sh",
                ],
                cwd=stage,
                env={
                    "LANG": "C.UTF-8",
                    "HOME": tmp,
                    "TMPDIR": tmp,
                    "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
                },
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
            )
        meta = {
            "schema": "smoother-capture/1",
            "revisions": REVISIONS,
            "sources": FILES,
            "runner": {name: digest(stage / name) for name in CODE},
            "jazzy": {
                pkg: ElementTree.parse(Path("/opt/ros/jazzy/share") / pkg / "package.xml").findtext(
                    "version"
                )
                for pkg in ("nav2_util", "rclcpp", "rosbag2_storage_mcap", "rclpy")
            },
            "arms": {},
        }
        for arm, (version, _) in ARMS.items():
            raw = stage / arm
            (clip,) = raw.glob("*.mcap")
            folder = output / arm
            folder.mkdir()
            dst = folder / "motion.mcap"
            shutil.copyfile(clip, dst)
            observed = json.loads((raw / "observed.json").read_bytes())
            if observed["binary"] != digest(stage / version / "build" / "smoother"):
                raise ValueError("Binary mismatch")
            meta["arms"][arm] = {
                **observed,
                "recording": digest(dst),
                "revision": REVISIONS[version],
            }
        (output / "capture.json").write_text(json.dumps(meta, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--source", type=Path)
    source.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    run(args.output, args.source)

"""Build four isolated Jazzy publishers and capture the K7 trial matrix."""

import argparse
import json
import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path
from xml.etree import ElementTree

from .protocol import ARMS, CODE, FILES, REVISIONS, SOURCE, digest, stage_sources

BASE = Path(__file__).resolve().parent


def run(output: Path, cache: Path | None):
    if os.geteuid() == 0 or platform.freedesktop_os_release().get("VERSION_ID") != "24.04":
        raise RuntimeError("Use an unprivileged Ubuntu 24.04 account")
    output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="k7-", dir="/tmp") as tmp:
        stage = Path(tmp)
        stage_sources(stage, cache)
        for name in CODE:
            shutil.copyfile(BASE / name, stage / name)
        with (output / "capture.log").open("xb") as log:
            subprocess.run(
                [
                    "timeout",
                    "-k",
                    "5",
                    "360",
                    "unshare",
                    "-Urnipf",
                    "--kill-child",
                    "--mount-proc",
                    "prlimit",
                    "--as=8589934592",
                    "--cpu=160",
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
        raw = stage / "trials.jsonl"
        meta = {
            "schema": "k7-capture/1",
            "revisions": REVISIONS,
            "sources": FILES,
            "runner": {name: digest(stage / name) for name in CODE},
            "implementations": {arm: digest(stage / arm / SOURCE) for arm in ARMS},
            "binaries": {arm: digest(stage / "build" / arm) for arm in ARMS},
            "jazzy": {
                pkg: ElementTree.parse(Path("/opt/ros/jazzy/share") / pkg / "package.xml").findtext(
                    "version"
                )
                for pkg in ("nav2_costmap_2d", "nav2_util", "rclcpp", "rmw_fastrtps_cpp", "rclpy")
            },
            "trials": digest(raw),
        }
        shutil.copyfile(raw, output / "trials.jsonl")
        (output / "capture.json").write_text(json.dumps(meta, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--source", type=Path)
    source.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    run(args.output, args.source)

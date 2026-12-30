"""Run a fixed, network-isolated velocity chain on an existing ROS 2 Jazzy host."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from xml.etree import ElementTree

from .fixture import CHANGES, REPEATS, deployment

ROOT = Path(__file__).resolve().parent
CODE = ("capture.py", "worker.py", "fixture.py")
BINARY = Path("/opt/ros/jazzy/lib/nav2_velocity_smoother/velocity_smoother")
COMMAND = """set -eo pipefail
test "$$" -eq 1
ip link set lo up
source /opt/ros/jazzy/setup.bash
export ROS_DOMAIN_ID=76 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST FASTDDS_BUILTIN_TRANSPORTS=UDPv4
export OPENBLAS_NUM_THREADS=1 ROS_LOCALHOST_ONLY=0
exec /usr/bin/python3 -B -s -u worker.py
"""


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(output):
    if os.geteuid() == 0 or not BINARY.is_file():
        raise RuntimeError("Requires non-root Linux with Jazzy velocity_smoother")
    output.mkdir(exist_ok=False, parents=True)
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        root = Path(tmp)
        for name in CODE:
            shutil.copyfile(ROOT / name, root / name)
        for arm in CHANGES:
            (root / arm).mkdir()
            for name, cfg in deployment(arm).items():
                (root / arm / f"{name}.json").write_text(json.dumps(cfg))
        with (output / "capture.log").open("xb") as log:
            subprocess.run(
                [
                    "timeout",
                    "-k",
                    "5",
                    "160",
                    "unshare",
                    "-Urnipf",
                    "--kill-child",
                    "--mount-proc",
                    "prlimit",
                    "--as=4294967296",
                    "--cpu=90",
                    "--core=0",
                    "--fsize=16777216",
                    "--",
                    "bash",
                    "-c",
                    COMMAND,
                ],
                env={
                    "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
                    "HOME": tmp,
                    "TMPDIR": tmp,
                    "LANG": "C.UTF-8",
                },
                cwd=tmp,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
            )
        data = {
            "runner": {k: sha(root / k) for k in CODE},
            "binary": sha(BINARY),
            "packages": {
                k: ElementTree.parse(Path("/opt/ros/jazzy/share") / k / "package.xml").findtext(
                    "version"
                )
                for k in ("nav2_velocity_smoother", "rclpy", "rmw_fastrtps_cpp")
            },
            "traces": {
                f"{arm}{rep}": json.loads((root / f"{arm}{rep}.json").read_bytes())
                for rep in range(REPEATS)
                for arm in CHANGES
            },
        }
        (output / "capture.json").write_bytes(
            (json.dumps(data, indent=2, sort_keys=True) + "\n").encode()
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    run(parser.parse_args().output)

"""Bounded Linux runner for a single navigation mission."""

import hashlib
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from xml.etree import ElementTree

BASE = Path(__file__).resolve().parent
CODE = ("supervise.py", "launch.sh", "worker.py", "stack.py", "corridor.sdf")
LIMITS = ["--as=17179869184", "--cpu=90", "--fsize=33554432", "--core=0", "--nofile=2048"]


def run(output):
    if os.geteuid() == 0 or platform.freedesktop_os_release().get("VERSION_ID") != "24.04":
        raise RuntimeError("Run as a regular Ubuntu 24.04 user")
    raw = sys.stdin.buffer.read(513)
    params = json.loads(raw)
    if (
        len(raw) > 512
        or sorted(params) != ["blackout_ms", "freeze_ms", "timeout_ms"]
        or type(params["timeout_ms"]) is not int
        or params["timeout_ms"] not in (400, 500, 700, 800)
        or any(
            type(value) is not int or not 1400 <= value <= 2400
            for value in (params["freeze_ms"], params["blackout_ms"])
        )
    ):
        raise ValueError("Invalid injection durations")
    output.mkdir(exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="nav2-corridor-") as temp:
        stage = Path(temp)
        for name in CODE:
            shutil.copyfile(BASE / name, stage / name)
        env = {
            "LANG": "C.UTF-8",
            "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
            "HOME": temp,
            "TMPDIR": temp,
        }
        version = subprocess.check_output(
            ["bash", "-c", "source /opt/ros/jazzy/setup.bash; gz sim --versions"],
            env=env,
            text=True,
            timeout=10,
        ).strip()
        if not version.startswith("8."):
            raise RuntimeError("Expected Gazebo Harmonic")
        meta = {
            "gazebo": version,
            "kernel": platform.release(),
            "limits": LIMITS,
            "wall_seconds": 110,
            "source": {
                name: hashlib.sha256((stage / name).read_bytes()).hexdigest() for name in CODE
            },
            "packages": {
                pkg: ElementTree.parse(Path("/opt/ros/jazzy/share") / pkg / "package.xml").findtext(
                    "version"
                )
                for pkg in ("nav2_bringup", "nav2_collision_monitor", "ros_gz_bridge")
            },
        }
        cancelled = output.parent / "cancel.request"
        if cancelled.exists():
            raise InterruptedError("Cancelled before start")
        with (output / "run.log").open("xb") as log:
            with subprocess.Popen(
                [
                    "timeout",
                    "-k",
                    "2",
                    "110",
                    "unshare",
                    "-Urnipf",
                    "--kill-child",
                    "--mount-proc",
                    "prlimit",
                    *LIMITS,
                    "--",
                    "bash",
                    stage / "launch.sh",
                    stage,
                ],
                stdin=subprocess.PIPE,
                start_new_session=True,
                cwd=stage,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=env,
            ) as process:
                deadline = time.monotonic() + 118
                try:
                    process.stdin.write(raw)
                    process.stdin.close()
                    while process.poll() is None:
                        if cancelled.exists() or time.monotonic() > deadline:
                            raise InterruptedError("Operator cancellation or deadline")
                        time.sleep(0.2)
                finally:
                    if process.poll() is None:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                if process.returncode != 0:
                    raise RuntimeError("Isolated mission failed")
        meta["effective"] = json.loads((stage / "effective.json").read_text())
        (output / "environment.json").write_text(json.dumps(meta, indent=2) + "\n")
        for name in ("nav2.yaml", "mission.mcap"):
            shutil.copyfile(stage / name, output / name)


if __name__ == "__main__":
    path = sys.argv[1]
    if len(path) > 2 and path[1] == ":":
        path = subprocess.check_output(["/usr/bin/wslpath", "-u", path], text=True).strip()
    run(Path(path).resolve())

"""Linux supervisor. Fixed local binaries only. No shell command from a suite."""

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from xml.etree import ElementTree

BASE = Path(__file__).resolve().parent
CODE = (
    "supervise.py",
    "launch.sh",
    "worker.py",
    "physics.py",
    "monitor.py",
    "world.sdf",
    "adapter_before.py",
    "adapter_after.py",
)
LIMITS = ["--as=8589934592", "--cpu=25", "--fsize=16777216", "--core=0", "--nofile=1024"]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(output, *, bridge=False, version=None):
    if os.geteuid() == 0 or platform.freedesktop_os_release().get("VERSION_ID") != "24.04":
        raise RuntimeError("Run as a regular Ubuntu 24.04 user")
    trials = json.load(sys.stdin)
    if not 8 <= len(trials) <= 32:
        raise ValueError("Invalid trial count")
    output.mkdir(exist_ok=False)
    clean = {"LANG": "C.UTF-8", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}
    with tempfile.TemporaryDirectory(prefix="nav2-bench-") as temp:
        stage = Path(temp)
        for name in CODE:
            shutil.copyfile(BASE / name, stage / name)
        files = list(CODE)
        if bridge:
            sys.path.insert(0, str(BASE))
            from bridge_profile import trusted_sources

            for name in ("bridge_profile.py", "bridge_relay.py"):
                shutil.copyfile(BASE / name, stage / name)
                files.append(name)
            sources = trusted_sources()
            if version:
                from bridge_versions import candidate_source

                sources["bridge_after.py"] = candidate_source(version)
                shutil.copyfile(BASE / "bridge_versions.py", stage / "bridge_versions.py")
                files.append("bridge_versions.py")
            for name, data in sources.items():
                (stage / name).write_bytes(data)
                files.append(name)
            if len(trials) != 12:
                raise ValueError("Expected two full bridge comparisons")
            for trial in trials:
                trial["bridge"] = True
        version = subprocess.check_output(
            ["bash", "-c", "source /opt/ros/jazzy/setup.bash; gz sim --versions"],
            env={**clean, "HOME": temp},
            text=True,
            timeout=10,
        ).strip()
        if not version.startswith("8."):
            raise RuntimeError("Expected Gazebo Harmonic")
        pkg = Path("/opt/ros/jazzy/share/nav2_collision_monitor/package.xml")
        environment = {
            "gazebo": version,
            "nav2": ElementTree.parse(pkg).findtext("version"),
            "nav2_sha256": sha(Path("/opt/ros/jazzy/lib/nav2_collision_monitor/collision_monitor")),
            "core_sha256": sha(Path("/opt/ros/jazzy/lib/libcollision_monitor_core.so")),
            "source": {name: sha(stage / name) for name in files},
            "limits": LIMITS,
            "profile": "private-net-ipc-pid/v1",
            "wall_seconds": 40,
            "kernel": platform.release(),
        }
        (output / "environment.json").write_text(json.dumps(environment, indent=2) + "\n")
        for i, trial in enumerate(trials):
            work = stage / str(i)
            work.mkdir()
            print(f"Trial {i + 1}/{len(trials)}", flush=True)
            started = time.monotonic()
            with (output / f"{i}.log").open("xb") as log:
                result = subprocess.run(
                    [
                        "timeout",
                        "-k",
                        "2",
                        "40",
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
                    input=json.dumps(trial).encode(),
                    cwd=work,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    env={**clean, "HOME": str(work), "TMPDIR": str(work)},
                    timeout=48,
                )
            (output / f"{i}.status.json").write_text(
                json.dumps(
                    {
                        "code": result.returncode,
                        "elapsed_ms": round((time.monotonic() - started) * 1000),
                    }
                )
            )
            if result.returncode:
                raise RuntimeError(f"Trial {i} failed. See {i}.log")
            for src, ext in [("result.mcap", "mcap"), ("motion.json", "json")]:
                shutil.copyfile(work / src, output / f"trial-{i}.{ext}")


if __name__ == "__main__":
    path = sys.argv[1]
    if len(path) > 2 and path[1] == ":":
        path = subprocess.check_output(["/usr/bin/wslpath", "-u", path], text=True).strip()
    options = sys.argv[2:]
    if options and (options[0] != "--bridge" or len(options) > 2):
        raise SystemExit("Unknown bench profile")
    run(
        Path(path).resolve(),
        bridge=bool(options),
        version=options[1] if len(options) == 2 else None,
    )

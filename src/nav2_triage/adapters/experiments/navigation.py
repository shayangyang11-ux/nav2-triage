"""Local trusted runner. A client never supplies a path, program or ROS arguments."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from threading import Event

import yaml

from nav2_triage.adapters.experiments.navigation_sources import origin, runner_digest
from nav2_triage.adapters.recording.navigation import read_mission
from nav2_triage.application.experiments.campaign import Campaign, Round
from nav2_triage.application.experiments.navigation import Trace, assess
from nav2_triage.application.ports import InputError


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _small(path: Path) -> bytes:
    with path.open("rb") as handle:
        data = handle.read(262145)
    if not 0 < len(data) <= 262144:
        raise InputError("invalid_output", "Invalid simulation metadata size")
    return data


class LocalNavigation:
    def __init__(self, root: Path, output: Path):
        self.scripts = root.resolve(strict=True) / "scripts"
        self.output = output.resolve()

    def _sources(self) -> dict[str, bytes]:
        files = [
            "run_navigation.py",
            *(
                "navigation_bench/" + name
                for name in ("supervise.py", "worker.py", "launch.sh", "stack.py", "corridor.sdf")
            ),
        ]
        return {name: _small(self.scripts / name) for name in files}

    def digest(self) -> str:
        return runner_digest(self._sources())

    def _path(self, job: Campaign, index: int) -> Path:
        return (
            self.output
            / job.plan.basis.experiment_id
            / f"round-{index + 1}-attempt-{job.attempts[index]}"
        )

    def recording_path(self, job: Campaign, index: int) -> Path:
        return self._path(job, index) / "capture" / "mission.mcap"

    def _inspect(self, job: Campaign, index: int) -> tuple[Round, Trace]:
        folder = self._path(job, index)
        capture = folder / "capture"
        plan = job.mission(index)
        raw = _small(folder / "plan.json")
        if (
            raw != (plan.model_dump_json(indent=2) + "\n").encode()
            or (folder / "failure.json").exists()
        ):
            raise InputError("invalid_output", "Invalid mission plan")
        env = _small(capture / "environment.json")
        params = _small(capture / "nav2.yaml")
        environment = json.loads(env)
        settings = yaml.safe_load(params)
        observed = environment.pop("effective")["source_timeout"]
        configured = settings["collision_monitor"]["ros__parameters"].pop("source_timeout")
        if observed != configured or configured != plan.timeout_ms / 1000:
            raise InputError("invalid_output", "Parameter readback differs from approval")
        controls = _sha(
            json.dumps([environment, settings], sort_keys=True, allow_nan=False).encode()
        )
        trace, recording = read_mission(self.recording_path(job, index))
        receipt = assess(
            plan,
            trace,
            plan_sha256=_sha(raw),
            environment_sha256=_sha(env),
            params_sha256=_sha(params),
            recording_sha256=recording,
        )
        if _small(folder / "receipt.json") != (receipt.model_dump_json(indent=2) + "\n").encode():
            raise InputError("invalid_output", "Recording does not match receipt")
        try:
            sources = self._sources()
        except (OSError, InputError):
            sources = {}
        trace.origin = origin(sources, job.plan.runner_sha256, params, configured, observed)
        return Round(attempt=job.attempts[index], receipt=receipt, controls_sha256=controls), trace

    def verify(self, job: Campaign, index: int) -> Trace:
        try:
            result, trace = self._inspect(job, index)
        except Exception as exc:
            raise InputError("invalid_output", "Round evidence unavailable") from exc
        if result != job.rounds[index]:
            raise InputError("invalid_output", "Round evidence changed")
        return trace

    def execute(self, job: Campaign, stop: Event) -> Round:
        index = len(job.rounds)
        folder = self._path(job, index)
        folder.parent.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(folder.parent).free < 256 * 1024 * 1024:
            raise InputError("disk_full", "Need 256 MiB free space")
        approved = folder.with_suffix(".json")
        with approved.open("xb") as handle:
            handle.write(job.mission(index).model_dump_json(indent=2).encode())
        if stop.is_set():
            raise InputError("operator_interrupt", "Interrupted before dispatch")
        command = [
            sys.executable,
            "-I",
            "-B",
            "-X",
            "utf8",
            str(self.scripts / "run_navigation.py"),
            "--plan",
            str(approved),
            "--output",
            str(folder),
        ]
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in {
                "SYSTEMROOT",
                "WINDIR",
                "TEMP",
                "TMP",
                "SYSTEMDRIVE",
                "USERPROFILE",
                "HOME",
                "LOCALAPPDATA",
                "LANG",
            }
        }
        env["PATH"] = (
            str(Path(env["SYSTEMROOT"]) / "System32") if os.name == "nt" else "/usr/bin:/bin"
        )
        deadline = time.monotonic() + job.plan.wall_seconds_per_attempt
        with (
            folder.with_suffix(".log").open("xb") as log,
            subprocess.Popen(
                command,
                cwd=self.scripts.parent,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
            ) as child,
        ):
            while child.poll() is None:
                if time.monotonic() > deadline:
                    child.kill()
                    raise InputError("deadline", "Simulation deadline")
                if stop.is_set() and folder.is_dir():
                    (folder / "cancel.request").touch(exist_ok=True)
                time.sleep(0.2)
            if child.returncode not in (0, 1):
                raise InputError("worker_error", "See local simulation log")
        if self.digest() != job.plan.runner_sha256:
            raise InputError("engine_changed", "Runner changed during execution")
        return self._inspect(job, index)[0]

"""Dispatch a pinned, trusted numerical kernel after applying native limits."""

import hashlib
import os
import platform
import subprocess
import sys
import sysconfig
import tempfile
import time
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from threading import Thread
from typing import BinaryIO

from nav2_triage.adapters.experiments.windows_job import job_limits
from nav2_triage.application.experiments.contracts import (
    MAX_INPUT,
    MAX_OUTPUT,
    TIME_LIMIT_MS,
    Engine,
    Sandbox,
    TimingInput,
    TimingResult,
)
from nav2_triage.application.experiments.runtime import WorkerFailure
from nav2_triage.application.inspect import parse_document
from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError

_WORKER = Path(__file__).with_name("timing_worker.py").resolve()
# Avoid a Windows venv redirector creating an unbudgeted second process.
_PYTHON = Path(str(getattr(sys, "_base_executable", None) or sys.executable)).resolve()


def _digest(*paths: Path) -> str:
    combined = hashlib.sha256()
    for path in paths:
        with path.open("rb") as stream:
            combined.update(hashlib.file_digest(stream, "sha256").digest())
    return combined.hexdigest()


def _write(stream: BinaryIO, payload: bytes) -> None:
    try:
        with stream:
            stream.write(payload)
    except OSError:
        # An early exit or cancellation closes the input pipe.
        pass


def _supervise(
    process: subprocess.Popen[bytes], payload: bytes, deadline: float, cancelled: Callable[[], bool]
) -> bytes | None:
    assert process.stdin and process.stdout
    writer = Thread(target=_write, args=(process.stdin, payload), daemon=True)
    writer.start()
    try:
        # The fixed reply fits the pipe. A stalled reader cannot block the deadline.
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise WorkerFailure("deadline")
            try:
                code = process.wait(timeout=min(left, 0.05))
                break
            except subprocess.TimeoutExpired:
                if cancelled():
                    return None
        if time.monotonic() >= deadline:
            raise WorkerFailure("deadline")
        if code == 71:
            raise WorkerFailure("sandbox_unavailable")
        if code == 72:
            raise WorkerFailure("engine_changed")
        if code == 73:
            raise WorkerFailure("resource_limit")
        if code != 0:
            raise WorkerFailure("worker_error")
        return process.stdout.read(MAX_OUTPUT + 1)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        writer.join()


class LocalTiming:
    def engine(self) -> Engine:
        if sys.platform not in ("win32", "linux"):
            raise StoreError(
                "sandbox_unavailable", "Native process limits require Windows or Linux"
            )
        binaries = [_PYTHON]
        if sys.platform == "win32":
            binaries.append(
                _PYTHON.with_name(f"python{sys.version_info.major}{sys.version_info.minor}.dll")
            )
        return Engine(
            worker_sha256=hashlib.sha256(_WORKER.read_bytes()).hexdigest(),
            python=platform.python_version(),
            sandbox=Sandbox(
                backend="windows_job" if sys.platform == "win32" else "linux_rlimit",
                # A clean Windows starter deliberately omits PROCESSOR_ARCHITECTURE.
                architecture=sysconfig.get_platform(),
                interpreter_sha256=_digest(*binaries),
                supervisor_sha256=_digest(
                    Path(__file__), Path(__file__).with_name("windows_job.py")
                ),
            ),
        )

    def execute(
        self, data: TimingInput, cancelled: Callable[[], bool], *, expected: Engine | None = None
    ) -> TimingResult | None:
        if cancelled():
            return None
        engine = self.engine()
        if expected is not None and engine != expected:
            raise WorkerFailure("engine_changed")
        guard = engine.sandbox
        if guard is None:
            raise WorkerFailure("sandbox_unavailable")
        payload = data.model_dump_json().encode()
        if len(payload) > MAX_INPUT:
            raise WorkerFailure("resource_limit")
        env: dict[str, str] = {"SystemRoot": os.environ["SystemRoot"]} if os.name == "nt" else {}
        deadline = time.monotonic() + TIME_LIMIT_MS / 1000
        with (
            tempfile.TemporaryDirectory(prefix="nt-experiment-") as folder,
            subprocess.Popen(
                [
                    str(_PYTHON),
                    "-I",
                    "-S",
                    "-B",
                    str(_WORKER),
                    str(os.getpid()),
                    engine.worker_sha256,
                ],
                cwd=folder,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                shell=False,
            ) as process,
        ):
            try:
                limits = (
                    job_limits(process.pid, guard.memory_mib, guard.cpu_seconds)
                    if guard.backend == "windows_job"
                    else nullcontext()
                )
                with limits:
                    raw = _supervise(process, payload, deadline, cancelled)
            except OSError as exc:
                raise WorkerFailure("sandbox_unavailable") from exc
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        if raw is None:
            return None
        if len(raw) > MAX_OUTPUT:
            raise WorkerFailure("invalid_output")
        try:
            return parse_document(raw, TimingResult)
        except InputError as exc:
            raise WorkerFailure("invalid_output") from exc

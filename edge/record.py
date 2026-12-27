"""Start an isolated, bounded live worker with python3 -m edge.record."""

import argparse
import json
import multiprocessing
import os
import signal
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from edge import collector_guard as guard
from edge.live import Selection, run_capture
from edge.recording import TERMINAL, Session, initial, persist
from edge.ros2_recorder import RosRecorder
from edge.window import validate_window

STARTUP_TIMEOUT = 30
CLOSE_TIMEOUT = 15


@contextmanager
def active_capture(folder):
    # Both processes hold a shared directory lock. A recovery reader needs exclusivity.
    if sys.platform != "linux":
        yield
        return
    import fcntl

    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def _worker(task, policy, receipt, folder, stop, window, selection=None):
    with active_capture(folder):
        _record(task, policy, receipt, folder, stop, window, selection)


def _record(task, policy, receipt, folder, stop, window, selection=None):
    import resource

    os.dup2(2, 1)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    terminating = False

    def terminate(*_):
        nonlocal terminating
        terminating = True

    signal.signal(signal.SIGTERM, terminate)
    parent = multiprocessing.parent_process()

    def cancelled():
        return terminating or (parent is not None and not parent.is_alive()) or stop.is_set()

    session = Session(folder, task, receipt, "ros2", cancelled=cancelled, window=window)
    # Single-file MCAP only. Do not raise inherited process limits.
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    cap = min(task["max_bytes"], soft) if soft != resource.RLIM_INFINITY else task["max_bytes"]
    if cap < guard.LIMIT:
        session.transition("blocked", "file_limit_too_small")
        return
    resource.setrlimit(resource.RLIMIT_FSIZE, (cap, hard))
    run_capture(session, RosRecorder(session, policy), selection)


def supervise(task, policy, receipt, folder, window=None, selection=None):
    folder.mkdir(mode=0o700, exist_ok=False)
    with active_capture(folder):
        return _supervise(task, policy, receipt, folder, window, selection)


def _supervise(task, policy, receipt, folder, window, selection=None):
    ctx = multiprocessing.get_context("spawn")
    stop = ctx.Event()
    process = ctx.Process(
        target=_worker, args=(task, policy, receipt, folder, stop, window, selection)
    )
    status = initial(task, receipt, "ros2")
    persist(folder, status)
    cancelled = False

    def request_stop(*_):
        nonlocal cancelled
        cancelled = True

    original = {sig: signal.signal(sig, request_stop) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        process.start()
        phase = "preparing"
        deadline = time.monotonic() + STARTUP_TIMEOUT
        timeout_reason = None
        while process.is_alive():
            process.join(0.25)
            status = guard.read(folder / "status.json")
            now = time.monotonic()
            if phase != status["state"]:
                phase = status["state"]
                if phase == "recording":
                    deadline = now + task["duration_s"] + 1
                else:
                    deadline = now + CLOSE_TIMEOUT
            if (cancelled or now >= deadline) and not stop.is_set():
                stop.set()
                if not cancelled:
                    timeout_reason = "watchdog_timeout"
                deadline = now + CLOSE_TIMEOUT
            if stop.is_set() and now >= deadline:
                timeout_reason = "worker_unresponsive"
                process.kill()
                break
        process.join(3)
        status = guard.read(folder / "status.json")
        if process.exitcode != 0 or status["state"] not in TERMINAL or timeout_reason:
            status.update(state="failed", reason=timeout_reason or "worker_exit", artifact=None)
            status.pop("quality_sha256", None)
            status.pop("window_progress", None)
            persist(folder, status)
        return status
    finally:
        if process.is_alive():
            process.kill()
            process.join(3)
        for sig, handler in original.items():
            signal.signal(sig, handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", type=Path)
    parser.add_argument("--policy", required=True, type=Path)
    parser.add_argument("--window", type=Path, help="Local single-incident retention settings")
    parser.add_argument("--task-sha256", required=True)
    parser.add_argument("--edge-model", type=Path)
    parser.add_argument("--edge-sha256")
    parser.add_argument("-o", "--output", required=True, type=Path, help="New local run directory")
    args = parser.parse_args()
    try:
        task = guard.read(args.task)
        policy = guard.read(args.policy)
        guard.verify_assignment(task, policy, args.task_sha256)
        window = guard.read(args.window) if args.window else None
        if args.window:
            validate_window(window, task)
        guard.require(sys.platform == "linux", "linux_required")
        guard.require(os.environ.get("ROS_VERSION") == "2", "ros_environment")
        selection = None
        if args.edge_model is not None or args.edge_sha256 is not None:
            guard.require(
                args.edge_model is not None and guard.matches(args.edge_sha256, guard.DIGEST),
                "edge_selection",
            )
            selection = Selection(args.edge_model, args.edge_sha256)
        result = supervise(task, policy, args.task_sha256, args.output.resolve(), window, selection)
        if selection and result["state"] in ("completed", "partial"):
            try:
                observation = guard.read(args.output / "edge.json")
                guard.require(observation["status_sha256"] == guard.digest(result), "edge_status")
                print("edge-sha256", guard.digest(observation), file=sys.stderr)
            except (KeyError, OSError, ValueError, TypeError, RecursionError):
                print("edge observation unavailable", file=sys.stderr)
    except guard.Denied as exc:
        result = {"state": "blocked", "reason": str(exc)}
    except FileExistsError:
        result = {"state": "blocked", "reason": "output_exists"}
    except (OSError, ValueError, RecursionError):
        result = {"state": "failed", "reason": "invalid_input_or_io"}
    print(json.dumps(result, sort_keys=True))
    return {"completed": 0, "partial": 1, "blocked": 2, "failed": 3}[result["state"]]


if __name__ == "__main__":
    sys.exit(main())

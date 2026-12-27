"""Foreground, one-shot edge service. No listener or remote control API."""

import argparse
import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path
from time import time_ns

from edge import collector_guard as guard
from edge import deployment
from edge.health import sample
from edge.live import Selection
from edge.record import supervise
from edge.recording import persist
from edge.runtime import Budget
from edge.runtime_probe import probe


@contextmanager
def exclusive(home):
    import fcntl

    fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise guard.Denied("device_busy") from exc
        yield
    finally:
        os.close(fd)


def log(folder, event, **details):
    row = {"unix_ns": time_ns(), "event": event, **details}
    with (folder / "events.jsonl").open("ab") as stream:
        stream.write((json.dumps(row, sort_keys=True) + "\n").encode())
        stream.flush()
        os.fsync(stream.fileno())


def run_job(home, site, policy, job):
    guard.require(
        sys.platform == "linux"
        and os.environ.get("ROS_VERSION") == "2"
        and os.environ.get("ROS_DISTRO") == site["distro"],
        "ros_environment",
    )
    guard.require(os.environ.get("ROS_DOMAIN_ID", "0") == str(site["domain_id"]), "domain_mismatch")
    with exclusive(home):
        folder, task, receipt = deployment.resolve(home, site, policy, job)
        guard.require(
            not (folder / "capture").exists() and not (folder / "started.json").exists(),
            "job_consumed",
        )
        persist(folder, {"job": job, "unix_ns": time_ns()}, "started")
        persist(home, {"job": job}, "current")
        log(folder, "started", job=job, task_sha256=receipt["task_sha256"])
        try:
            result = supervise(
                task,
                policy,
                receipt["task_sha256"],
                folder / "capture",
                receipt["window"],
                Selection(home / "model.json", site["model_sha256"]),
            )
        except Exception:
            log(folder, "failed")
            raise
        outcome = {"state": result["state"], "edge_sha256": None, "advisory": "unavailable"}
        try:
            side = guard.read(folder / "capture/edge.json")
            guard.require(side["status_sha256"] == guard.digest(result), "edge_status")
            outcome.update(
                edge_sha256=guard.digest(side), advisory="degraded" if side["failure"] else "ended"
            )
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            pass
        persist(folder, outcome, "outcome")
        log(folder, "finished", **outcome)
        return {"job": job, **outcome}


def status(home, site):
    view = {
        "schema_version": "edge-service/v1",
        "device_id": site["device_id"],
        "version": site["version"],
        "package_sha256": site["package_sha256"],
        "policy_sha256": site["policy_sha256"],
        "model_version": site["model_version"],
        "distro": site["distro"],
        "state": "idle",
        "advisory": "unavailable",
        "job": None,
        "messages": 0,
        "scans": 0,
    }
    if not (home / "current.json").exists():
        return view
    job = guard.read(home / "current.json")["job"]
    folder = deployment.job_path(home, job)
    view.update(job=job, state="starting")
    capture = folder / "capture"
    if (capture / "status.json").exists():
        data = guard.read(capture / "status.json")
        guard.require(
            data["device_id"] == site["device_id"]
            and data["task_sha256"] == guard.read(folder / "assignment.json")["task_sha256"],
            "status_mismatch",
        )
        view.update(state=data["state"], messages=sum(data["counts"].values()))
        health = sample(capture)
        view.update(advisory=health["advisory"], scans=health.get("sensors", {}).get("scans", 0))
    if (folder / "outcome.json").exists():
        outcome = guard.read(folder / "outcome.json")
        view.update(state=outcome["state"], advisory=outcome["advisory"])
    elif sys.platform == "linux":
        try:
            with exclusive(home):
                if not (folder / "outcome.json").exists():
                    view.update(state="interrupted", advisory="unavailable")
        except guard.Denied:
            pass
    return view


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=deployment.default_home())
    sub = parser.add_subparsers(dest="action", required=True)
    install = sub.add_parser("register")
    install.add_argument("--device", required=True)
    install.add_argument("--policy", type=Path, required=True)
    install.add_argument("--distro", choices=("humble", "jazzy"), required=True)
    sub.add_parser("probe")
    sub.add_parser("status")
    prepare = sub.add_parser("assign")
    prepare.add_argument("--task", type=Path, required=True)
    prepare.add_argument("--task-sha256", required=True)
    prepare.add_argument("--window", type=Path)
    sub.add_parser("run").add_argument("job")
    args = parser.parse_args()
    package = Path(sys.argv[0]).resolve()
    home = args.home.resolve()
    os.umask(0o077)
    code = 0
    try:
        if args.action == "register":
            result = deployment.register(home, package, args.policy, args.device, args.distro)
        else:
            site, policy = deployment.load_site(home, package)
            if args.action == "status":
                result = status(home, site)
            elif args.action == "probe":
                result = probe(home / "model.json", site["model_sha256"], Budget())
                code = 2 if result["stats"]["failure"] else 0
            elif args.action == "assign":
                job = deployment.assign(
                    home, site, policy, args.task, args.task_sha256, args.window
                )
                log(
                    deployment.job_path(home, job),
                    "assigned",
                    job=job,
                    task_sha256=args.task_sha256,
                )
                result = {"job": job}
            else:
                result = run_job(home, site, policy, args.job)
                code = {"completed": 0, "partial": 1, "blocked": 2, "failed": 3}[result["state"]]
    except guard.Denied as error:
        result = {"state": "blocked", "reason": str(error)}
        code = 2
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        result = {"state": "failed", "reason": "invalid_data_or_io"}
        code = 3
    print(json.dumps(result, sort_keys=True))
    raise SystemExit(code)

"""Local device registration and immutable, single-use capture assignments."""

import io
import json
import secrets
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from edge import collector_guard as guard
from edge.linear import Model
from edge.recording import persist
from edge.window import validate_window


def default_home():
    return Path.home() / ".local/share/nav2-triage"


def unit(distro, domain):
    return f"""[Unit]
Description=Nav2 Triage read-only capture %i

[Service]
Type=exec
WorkingDirectory=%h/.local/share/nav2-triage
Environment=ROS_DOMAIN_ID={domain}
ExecStart=/bin/bash ./launch.sh %i
Restart=no
KillMode=mixed
TimeoutStopSec=35
UMask=0077
NoNewPrivileges=yes
"""


def register(home, package, policy_path, device, distro):
    policy = guard.read(policy_path)
    guard.verify_policy(policy)
    guard.require(policy["device_id"] == device, "device_mismatch")
    guard.require(
        distro in ("humble", "jazzy") and distro in policy["distributions"], "ros_environment"
    )
    guard.require(not home.exists() and not home.is_symlink(), "already_registered")
    binary = package.read_bytes()
    with ZipFile(io.BytesIO(binary)) as archive:
        release = json.loads(archive.read("release.json"))
        weights = archive.read("model.json")
    site = {
        "schema_version": "edge-site/v1",
        "device_id": device,
        "distro": distro,
        "domain_id": policy["domain_id"],
        "policy_sha256": guard.digest(policy),
        "package_sha256": sha256(binary).hexdigest(),
        **release,
    }
    home.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=home.parent) as tmp:
        stage = Path(tmp) / "site"
        stage.mkdir(mode=0o700)
        (stage / "jobs").mkdir(mode=0o700)
        (stage / "edge.pyz").write_bytes(binary)
        (stage / "model.json").write_bytes(weights)
        Model.load(stage / "model.json", site["model_sha256"])
        (stage / "launch.sh").write_bytes(
            f'set -e\nsource /opt/ros/{distro}/setup.bash\nexec /usr/bin/python3 -s edge.pyz run "$1"\n'.encode()
        )
        (stage / "nav2-edge@.service").write_bytes(unit(distro, policy["domain_id"]).encode())
        persist(stage, policy, "policy")
        persist(stage, site, "registration")
        stage.rename(home)
    return site


def load_site(home, package):
    site = guard.read(home / "registration.json")
    policy = guard.read(home / "policy.json")
    guard.verify_policy(policy)
    guard.require(
        site["schema_version"] == "edge-site/v1"
        and site["package_sha256"] == sha256(package.read_bytes()).hexdigest(),
        "package_changed",
    )
    guard.require(
        site["policy_sha256"] == guard.digest(policy)
        and site["device_id"] == policy["device_id"]
        and site["domain_id"] == policy["domain_id"]
        and site["distro"] in policy["distributions"],
        "policy_changed",
    )
    return site, policy


def job_path(home, job):
    guard.require(guard.matches(job, guard.DIGEST), "invalid_job")
    folder = home / "jobs" / job
    guard.require(not folder.is_symlink() and folder.is_dir(), "missing_job")
    return folder


def assign(home, site, policy, task_path, pin, window_path=None):
    task = guard.read(task_path)
    guard.verify_assignment(task, policy, pin)
    window = guard.read(window_path) if window_path else None
    if window_path:
        validate_window(window, task)
    receipt = {
        "site_sha256": guard.digest(site),
        "task_sha256": pin,
        "window": window,
        "nonce": secrets.token_hex(16),
    }
    job = guard.digest(receipt)
    folder = home / "jobs" / job
    folder.mkdir(mode=0o700)
    persist(folder, task, "task")
    persist(folder, receipt, "assignment")
    return job


def resolve(home, site, policy, job):
    folder = job_path(home, job)
    receipt = guard.read(folder / "assignment.json")
    guard.require(
        guard.digest(receipt) == job and receipt["site_sha256"] == guard.digest(site),
        "assignment_changed",
    )
    task = guard.read(folder / "task.json")
    guard.verify_assignment(task, policy, receipt["task_sha256"])
    if receipt["window"] is not None:
        validate_window(receipt["window"], task)
    return folder, task, receipt

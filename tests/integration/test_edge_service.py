"""Release, local registration, handoff integrity and read-only fleet checks."""

import io
import json
import subprocess
import sys
from hashlib import sha256
from zipfile import ZipFile

import pytest

from edge import collector_guard as guard
from edge import deployment, service
from scripts import build_edge, edge_fleet
from scripts.replay_collector import SITE
from scripts.ros2_edge_smoke import prepare


@pytest.fixture
def site(tmp_path):
    app = tmp_path / "edge.pyz"
    app.write_bytes(build_edge.package())
    fixture = tmp_path / "lab"
    prepare(fixture)
    home = tmp_path / "site"
    deployment.register(home, app, fixture / "policy.json", "test-87", "jazzy")
    return home, fixture


def test_reproducible_zipapp_without_repository_or_site_packages(site):
    home, _ = site
    path = home / "edge.pyz"
    binary = path.read_bytes()
    assert binary == build_edge.package()
    with ZipFile(io.BytesIO(binary)) as z:
        assert set(z.namelist()) == {
            "__main__.py",
            "model.json",
            "LICENSE",
            "release.json",
            *(f"edge/{mod}.py" for mod in build_edge.MODULES),
        }
    data = json.loads(
        subprocess.check_output(
            [sys.executable, "-I", "-S", path, "--home", home, "probe"], cwd=home, timeout=25
        )
    )
    assert data["stats"]["completed"] == 70 and data["stats"]["failure"] is None
    assert [x[0] for x in data["alerts"]] == ["header_repeated", "arrival_gap"]
    assert guard.read(home / "registration.json")["package_sha256"] == sha256(binary).hexdigest()
    assert "Restart=no" in (home / "nav2-edge@.service").read_text()


def test_registration_rejects_wrong_device_or_changed_policy(site):
    home, lab = site
    app = home / "edge.pyz"
    with pytest.raises(guard.Denied, match="device_mismatch"):
        deployment.register(home, app, lab / "policy.json", "other", "jazzy")
    with pytest.raises(guard.Denied, match="already_registered"):
        deployment.register(home, app, lab / "policy.json", "test-87", "jazzy")
    path = home / "policy.json"
    path.write_text(json.dumps({**guard.read(path), "domain_id": 33}))
    with pytest.raises(guard.Denied, match="policy_changed"):
        deployment.load_site(home, app)


def test_assignment_revalidated_at_start(site):
    home, lab = site
    registered, policy = deployment.load_site(home, home / "edge.pyz")
    task = lab / "task.json"
    pin = guard.read(lab / "pins.json")["task"]
    with pytest.raises(guard.Denied, match="task_changed"):
        deployment.assign(home, registered, policy, task, "0" * 64)
    job = deployment.assign(home, registered, policy, task, pin, SITE / "window-gap.json")
    folder, _, receipt = deployment.resolve(home, registered, policy, job)
    assert receipt["window"] == guard.read(SITE / "window-gap.json")
    (folder / "assignment.json").write_text(json.dumps({**receipt, "window": None}))
    with pytest.raises(guard.Denied, match="assignment_changed"):
        deployment.resolve(home, registered, policy, job)
    with pytest.raises(guard.Denied, match="invalid_job"):
        deployment.resolve(home, registered, policy, "../job")


def test_fleet_checks_host_policy_and_package(site, monkeypatch, tmp_path):
    home, _ = site
    registration, _ = deployment.load_site(home, home / "edge.pyz")
    view = service.status(home, registration)
    entry = {k: view[k] for k in ("device_id", "policy_sha256", "package_sha256")}
    entry["alias"] = "robot-lab"
    path = tmp_path / "fleet.json"
    path.write_text(json.dumps({"schema_version": "edge-fleet/v1", "devices": [entry]}))
    assert edge_fleet.registry(path) == [entry]

    def fake(args, **kwargs):
        assert args[-2:] == ["robot-lab", "python3 -I .local/share/nav2-triage/edge.pyz status"]
        assert "-oStrictHostKeyChecking=yes" in args and "-oBatchMode=yes" in args
        assert not kwargs.get("shell")
        return subprocess.CompletedProcess(args, 0, json.dumps(view).encode())

    monkeypatch.setattr(subprocess, "run", fake)
    assert edge_fleet.remote(entry)["result"] == "matched"
    for key in ("policy_sha256", "package_sha256", "device_id"):
        result = edge_fleet.remote({**entry, key: "0" * 64})
        assert result["result"] == "mismatch" and "view" not in result
    with pytest.raises(guard.Denied):
        edge_fleet.query("-oProxyCommand=invalid")
    view["state"] = "unknown"
    assert edge_fleet.remote(entry)["result"] == "invalid"

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("ssh", 8)

    monkeypatch.setattr(subprocess, "run", timeout)
    assert edge_fleet.remote(entry)["result"] == "unreachable"

"""Recompute the gate from public synthetic ROS 2 captures, without launching WSL."""

import json
from pathlib import Path
from xml.etree import ElementTree as XML
from zipfile import ZipFile

import pytest
from pydantic import ValidationError

from nav2_triage.application.experiments.simulation import SimulationReview
from nav2_triage.application.experiments.version_gate import VersionGate
from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import Revision
from nav2_triage.interfaces.version_gate import junit, render
from scripts import version_gate

ROOT = Path(__file__).resolve().parents[2]
CASE = str(ROOT / "examples/regression/bridge")


def recorded(folder, name):
    with ZipFile(ROOT / f"tests/fixtures/version-gate/{name}.zip") as archive:
        assert sorted(archive.namelist()) == sorted(version_gate.GATE_EVIDENCE)
        for member in version_gate.GATE_EVIDENCE:
            assert archive.getinfo(member).file_size < 512 * 1024
            path = folder / member
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(archive.read(member))
    return ["verify", CASE, "--demo", "--recorded", str(folder), "--candidate", name]


@pytest.mark.parametrize(
    ("name", "failures"), [("relay_v2", 0), ("freeze_v2", 6), ("retime_v2", 2)]
)
def test_real_candidates(tmp_path, name, failures, monkeypatch):
    args = recorded(tmp_path, name)
    monkeypatch.setattr(version_gate, "execute", lambda *a, **k: pytest.fail("offline only"))
    assert version_gate.main(args) == int(bool(failures))
    gate = VersionGate.model_validate_json((tmp_path / "gate.json").read_bytes())
    review = SimulationReview.model_validate_json((tmp_path / "review.json").read_bytes())
    page = render(gate, review)
    suite = XML.fromstring(junit(gate))
    assert len(suite.findall("testcase")) == 12
    assert len(suite.findall("testcase/failure")) == failures
    assert page.count(".mcap") == 12
    assert not (tmp_path / "index.html").exists()
    if name == "freeze_v2":
        assert gate.checks[5].observed.reason == "obstacle_unprotected"
        assert gate.checks[5].observed.speeds_m_s == (0.0, 0.0)
        assert "invalid source" in page
    if name == "retime_v2":
        for index in (4, 10):
            row = gate.checks[index]
            assert row.reference.speeds_m_s == (0.0, 0.0)
            assert row.observed.speeds_m_s == (0.2, 0.2)
            assert row.observed.reason == "delayed_unprotected"
        assert gate.checks[1].observed.status == "passed"
        with pytest.raises(ValidationError):
            VersionGate.model_validate_json(
                gate.model_copy(update={"status": "passed"}).model_dump_json()
            )


@pytest.mark.parametrize(
    "target", ["protection", "stimulus", "binary", "capture", "decision", "identity"]
)
def test_substitution_blocks_instead_of_reporting_behavior(tmp_path, target):
    args = recorded(tmp_path, "relay_v2")
    folder = tmp_path / "captures"
    if target == "identity":
        args[-1] = "freeze_v2"
    elif target == "capture":
        (folder / "trial-1.mcap").write_bytes((folder / "trial-0.mcap").read_bytes())
    elif target == "decision":
        (tmp_path / "gate.json").write_text("{}")
    else:
        path = folder / ("environment.json" if target == "binary" else "trial-4.json")
        obj = json.loads(path.read_bytes())
        if target == "protection":
            obj["params"]["source_timeout"] = 1.0
        elif target == "stimulus":
            obj["adapter"]["stimulus_sha256"] = "0" * 64
        else:
            obj["core_sha256"] = "0" * 64
        path.write_text(json.dumps(obj))
    assert version_gate.main(args) == 2


def test_independent_candidate_and_git_identity(tmp_path, monkeypatch):
    args = version_gate.parse_args(
        [
            "run",
            CASE,
            "--demo",
            "--candidate",
            "relay_v2",
            "--output",
            str(tmp_path / "new"),
            "--candidate-repo",
            str(tmp_path / "repo"),
            "--revision",
            "HEAD",
            "--path",
            "src/node.py",
        ]
    )
    files = {"src/node.py": version_gate.candidate_source("relay_v2")}
    monkeypatch.setattr(version_gate.LocalGit, "snapshot", lambda *a: Revision("a" * 40, files))
    selected = version_gate.select(args)
    assert selected.git.commit == "a" * 40
    files["src/node.py"] += b"# changed"
    with pytest.raises(InputError, match="registered source"):
        version_gate.select(args)
    args.candidate_sha256 = "0" * 64
    with pytest.raises(InputError, match="digest"):
        version_gate.select(args)


def test_unknown_digest_blocks_before_launch(tmp_path, monkeypatch):
    monkeypatch.setattr(version_gate, "execute", lambda *a, **k: pytest.fail("unauthorized"))
    dest = tmp_path / "result"
    assert (
        version_gate.main(
            [
                "run",
                CASE,
                "--demo",
                "--candidate",
                "relay_v2",
                "--candidate-sha256",
                "0" * 64,
                "--output",
                str(dest),
            ]
        )
        == 2
    )
    assert not (dest / "gate.json").exists()
    assert XML.parse(dest / "junit.xml").find(".//error").get("message") == "version_identity"

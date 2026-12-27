"""Portable evidence round trips, including interrupted and untrusted inputs."""

import hashlib
import json
from zipfile import ZipFile

import pytest
from jsonschema import Draft202012Validator

from edge import collector_guard as guard
from edge.recording import Session
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.adapters.storage.bundles import ZipBundles
from nav2_triage.application.collector import prepare_task
from nav2_triage.application.ports import InputError
from nav2_triage.interfaces.cli import execute
from scripts.replay_collector import ROOT, SITE, Replay, replay
from scripts.replay_interruption import demonstrate


@pytest.fixture
def capture(tmp_path):
    folder = tmp_path / "run"
    replay(folder, window=True)
    return folder


def test_verified_window_is_deterministic_and_excludes_unrelated_files(tmp_path, capture, capsys):
    (capture / ".env").write_text("excluded", encoding="utf-8")
    (capture / "policy.json").write_bytes((SITE / "policy.json").read_bytes())
    output = tmp_path / "window.zip"
    store = ZipBundles()
    target = SITE / "target.json"
    assert (
        execute(
            [
                "collector-export",
                str(capture),
                "--target",
                str(target),
                "-o",
                str(output),
                "--json",
            ],
            McapReader(),
            bundles=store,
        )
        == 0
    )
    receipt = json.loads(capsys.readouterr().out)
    sha = hashlib.sha256(output.read_bytes()).hexdigest()
    assert receipt["archive_sha256"] == sha
    assert (
        execute(
            ["collector-verify", str(output), "--sha256", sha, "--json"],
            McapReader(),
            bundles=store,
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out) == receipt
    for suffix, value in (("bundle-check", receipt), ("bundle", receipt["index"])):
        Draft202012Validator(
            guard.read(ROOT / f"contracts/v1/collector-{suffix}.schema.json")
        ).validate(value)
    assert receipt["index"]["findings"] == ["header_repeated:/demo/scan"]
    with ZipFile(output) as z:
        assert set(z.namelist()) == {
            "bundle.json",
            "status.json",
            "target.json",
            "task.json",
            "quality.json",
            "bag/replay.mcap",
        }
        assert z.read("bag/replay.mcap") == (capture / "bag/replay.mcap").read_bytes()
    assert store.export(capture, tmp_path / "copy.zip", target=target).archive_sha256 == sha
    with pytest.raises(InputError, match="digest"):
        store.verify(output, "0" * 64)
    with pytest.raises(InputError, match=r"new \.zip"):
        store.export(capture, output)


def test_interrupted_bundle_keeps_recovery_identity_and_counts(tmp_path):
    root = tmp_path / "demo"
    demonstrate(root)
    store = ZipBundles()
    out = tmp_path / "recovered.zip"
    result = store.export(root / "recovered", out, root / "task.json")
    assert result.index.state == "partial" and result.index.origin == "recovery"
    assert sum(result.index.counts.values()) == 36
    assert set(result.index.documents) == {"task.json", "recovery.json"}
    assert "quality_unavailable" in result.index.findings
    assert result == store.verify(out)
    with pytest.raises(InputError):
        store.export(root / "interrupted", tmp_path / "unsafe.zip", root / "task.json")


def test_operator_stop_is_not_upgraded_to_complete(tmp_path):
    root = tmp_path / "run"
    root.mkdir()
    path = root / "task.json"
    receipt = prepare_task(
        SITE / "request.json", SITE / "target.json", SITE / "policy.json", None, path
    )
    task = guard.read(path)
    source = Replay(root, task)
    session = Session(
        root,
        task,
        receipt,
        "offline_replay",
        clock=lambda: source.now,
        cancelled=lambda: source.now > 300_000_000,
    )
    session.run(source)
    result = ZipBundles().export(root, tmp_path / "partial.zip")
    assert result.index.state == "partial" and result.index.origin == "capture"
    assert "partial_capture" in result.index.findings


@pytest.mark.parametrize(
    "change", ["target", "task", "payload", "missing_quality", "counts", "mcap", "mix", "unsealed"]
)
def test_bad_sources_never_publish(tmp_path, capture, change):
    target = tmp_path / "target.json"
    target.write_bytes((SITE / "target.json").read_bytes())
    status = guard.read(capture / "status.json")
    if change == "target":
        data = guard.read(target)
        data["device"]["device_id"] = "other"
        target.write_text(json.dumps(data), encoding="utf-8")
    elif change == "task":
        path = capture / "task.json"
        path.write_text(json.dumps({**guard.read(path), "duration_s": 40}), encoding="utf-8")
    elif change == "payload":
        status["payload_bytes"] += 1
    elif change == "missing_quality":
        (capture / "quality.json").rename(capture / "unrelated.json")
    elif change == "counts":
        # Simulate mutually consistent sidecars which contradict the MCAP.
        quality = guard.read(capture / "quality.json")
        c = quality["channels"][0]
        c["count"] += 1
        quality["window"]["seen"] += 1
        status["counts"][c["topic"]] += 1
        status["quality_sha256"] = guard.digest(quality)
        (capture / "quality.json").write_text(json.dumps(quality), encoding="utf-8")
    elif change == "mcap":
        with (capture / "bag/replay.mcap").open("r+b") as stream:
            stream.write(b"!")
    elif change == "mix":
        (capture / "recovery.json").write_text("{}", encoding="utf-8")
    else:
        status.update(state="recording", artifact=None)
    (capture / "status.json").write_text(json.dumps(status), encoding="utf-8")
    out = tmp_path / "bad.zip"
    with pytest.raises(InputError) as exc:
        ZipBundles().export(capture, out, target=target)
    if change in ("counts", "payload"):
        assert exc.value.code == "recording_mismatch"
    assert not out.exists() and not list(tmp_path.glob(".bundle-*"))


@pytest.mark.parametrize("change", ["extra", "path", "index", "report", "truncated", "duplicate"])
def test_reject_edited_archives_without_extracting(tmp_path, capture, change):
    store = ZipBundles()
    original = tmp_path / "original.zip"
    store.export(capture, original)
    out = tmp_path / "changed.zip"
    with ZipFile(original) as src, ZipFile(out, "w") as dest:
        for entry in src.infolist():
            data = src.read(entry)
            if change == "index" and entry.filename == "bundle.json":
                data = data.replace(b"completed", b"partial")
            if change == "report" and entry.filename == "quality.json":
                data += b" "
            dest.writestr(entry, data)
        if change in ("extra", "path"):
            dest.writestr("../outside" if change == "path" else "notes.txt", b"unexpected")
        if change == "duplicate":
            with pytest.warns(UserWarning, match="Duplicate"):
                dest.writestr("task.json", b"{}")
    if change == "truncated":
        out.write_bytes(out.read_bytes()[:-1])
    with pytest.raises(InputError):
        store.verify(out)
    assert not (tmp_path.parent / "outside").exists()

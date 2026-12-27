"""Capture ZIPs must survive investigation, handoff and byte-for-byte re-export."""

import asyncio
import json

import httpx
import pytest

from edge import collector_guard as guard
from edge.recording import Session
from nav2_triage.adapters.storage.bundles import ZipBundles
from nav2_triage.application.collector import prepare_task
from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError
from nav2_triage.application.workbench.cases import ArchiveSource
from nav2_triage.application.workbench.reviews import Submit, submit
from nav2_triage.bootstrap import local_runtime
from nav2_triage.domain.cases import Assessment, Handoff
from nav2_triage.interfaces.http.app import create_app
from nav2_triage.interfaces.report import render_report
from scripts.replay_collector import SITE, Replay, replay
from scripts.replay_interruption import demonstrate

TARGET = SITE / "target.json"
ORIGIN = "http://127.0.0.1:8765"


def test_capture_zip_web_investigation(tmp_path):
    runtime = local_runtime(tmp_path / "work.sqlite")
    app = create_app(runtime, port=8765, code="initial")
    capture = tmp_path / "capture"
    replay(capture, window=True)
    archive = tmp_path / "input.zip"
    check = ZipBundles().export(capture, archive, target=TARGET)
    files = {"bundle": ("untrusted.zip", archive.read_bytes())}

    async def exercise():
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url=ORIGIN + "/api/v1/",
                headers={"Origin": ORIGIN},
            ) as client,
        ):
            token = await client.post("session", headers={"Authorization": "Bearer initial"})
            client.headers["X-CSRF-Token"] = token.json()["csrf_token"]
            mixed = await client.post("imports", files=files | {"manifest": ("a.json", b"{}")})
            assert mixed.json()["code"] == "mixed_import"
            wrong = await client.post("imports", files=files, data={"sha256": "0" * 64})
            assert wrong.json()["code"] == "bundle_digest"
            upload = await client.post(
                "imports", files=files, data={"sha256": check.archive_sha256}
            )
            preview = upload.raise_for_status().json()
            assert (await client.get("cases")).json()["cases"] == []
            key = preview["import_id"]
            material = preview["material"]
            origin = material["capture"]
            assert origin["archive_sha256"] == check.archive_sha256
            assert origin["messages"] == 46 and origin["mode"] == "offline_replay"
            assert origin["findings"] == ["header_repeated:/demo/scan"]
            cmd = {"title": "Window", "import_id": key, "bundle_id": material["bundle_id"]}
            headers = {"Idempotency-Key": key}
            case = (await client.post("cases", json=cmd, headers=headers)).raise_for_status().json()
            assert (await client.post("cases", json=cmd, headers=headers)).json() == case
            rev = case["revisions"][0]
            assert rev["material"] == material and rev["runs"] == []
            job = (
                (
                    await client.post(
                        "revisions/" + rev["revision_id"] + "/runs",
                        headers={"If-Match": '"1"', "Idempotency-Key": "start"},
                    )
                )
                .raise_for_status()
                .json()
            )
            for _ in range(200):
                job = (await client.get("jobs/" + job["job_id"])).json()
                if job["status"] == "completed":
                    break
                await asyncio.sleep(0.025)
            assert job["status"] == "completed"
            run = job["run_id"]
            timeline = (await client.get("runs/" + run + "/timeline")).raise_for_status().json()
            times = [int(r["log_ns"]) for r in timeline["records"]]
            assert len(times) == 46
            assert timeline["window"] == {
                "start_ns": str(min(times)),
                "end_ns": str(max(times) + 1),
            }
            report = runtime.bench.report(case["case_id"], run, runtime.archive(None))
            assert report.capture.model_dump(mode="json") == origin
            assert (
                check.archive_sha256
                in render_report(report).split('<script type="application/json"')[0]
            )

    asyncio.run(exercise())


def test_external_profile_and_managed_archive(tmp_path):
    db = tmp_path / "cases.sqlite"
    bench = local_runtime(db).bench
    folder = tmp_path / "data"
    replay(folder)
    archive = tmp_path / "input.zip"
    ZipBundles().export(folder, archive)
    with pytest.raises(InputError) as missing:
        bench.preview(archive)
    assert missing.value.code == "missing_target"
    altered = tmp_path / "other.json"
    original = json.loads(TARGET.read_bytes())
    original["device"]["device_id"] = "other-device"
    altered.write_text(json.dumps(original), encoding="utf-8")
    with pytest.raises(InputError) as mismatch:
        bench.preview(ArchiveSource(archive, altered))
    assert mismatch.value.code == "target_mismatch"
    source = ArchiveSource(archive, TARGET)
    initial = bench.preview(source)
    with pytest.raises(InputError) as changed:
        bench.create(source, "Bad", expected_bundle="a" * 64)
    assert changed.value.code == "snapshot_changed"
    case = bench.create(source, "Recording", expected_bundle=initial.bundle_id)
    assert bench.verify(case.case_id) == case
    out = tmp_path / "export"
    bench.export(case.case_id, 1, out)
    assert (out / "capture.zip").read_bytes() == archive.read_bytes()
    assert (out / "target.json").read_bytes() == TARGET.read_bytes()
    assert (out / "recording.mcap").read_bytes() == (folder / "bag/replay.mcap").read_bytes()
    manifest = json.loads((out / "manifest.json").read_bytes())
    assert original["motion"].items() <= manifest["deployment"]["motion"].items()
    assert manifest["role_clocks"] == {} and manifest["parameters"] is None
    (tmp_path / "cases.sqlite.assets" / initial.bundle_id / "capture.zip").write_bytes(b"changed")
    with pytest.raises(StoreError) as corrupt:
        bench.verify(case.case_id)
    assert corrupt.value.code == "corrupt_material"


def test_recovered_zip_is_never_promoted(tmp_path):
    root = tmp_path / "incident"
    demonstrate(root)
    out = tmp_path / "recovered.zip"
    ZipBundles().export(root / "recovered", out, root / "task.json", target=TARGET)
    runtime = local_runtime(tmp_path / "cases.sqlite")
    with runtime.queue.owner(False):
        case = runtime.bench.create(out, "Recovered")
        rev = case.revisions[0]
        runtime.queue.admit("start", rev.revision_id, 1, "start", None)
        runtime.execute(runtime.queue.claim())
        run = runtime.queue.detail(case.case_id).selected_run_id
        report = runtime.bench.report(case.case_id, run, runtime.archive(None))
        c = report.capture
        assert c == rev.material.capture
        assert c.origin == "recovery" and c.state == "partial"
        assert "quality_unavailable" in c.findings
        assert "中断恢复 · 部分证据" in render_report(report)


def test_follow_up_requires_the_reviewed_plan(tmp_path):
    runtime = local_runtime(tmp_path / "source.sqlite")
    bench, queue = runtime.bench, runtime.queue
    with queue.owner(False):
        replay(tmp_path / "short", window=True)
        initial = tmp_path / "first.zip"
        ZipBundles().export(tmp_path / "short", initial, target=TARGET)
        case = bench.create(initial, "Source")
        cid = case.case_id
        queue.admit("start", case.revisions[0].revision_id, 1, "start", None)
        runtime.execute(queue.claim())
        rid = queue.detail(cid).selected_run_id
        review = submit(
            runtime,
            cid,
            2,
            "collect",
            Submit(run_id=rid, actor="Reviewer", action="collect", reason="Verify motion"),
        )
        assert review.plan.purpose == "motion_coverage"
        assert [s.role for s in review.plan.streams] == json.loads(TARGET.read_bytes())[
            "control_chain"
        ]
        plan = tmp_path / "plan.json"
        plan.write_text(review.plan.model_dump_json(), encoding="utf-8")
        folder = tmp_path / "follow"
        folder.mkdir()
        path = folder / "task.json"
        receipt = prepare_task(SITE / "request.json", TARGET, SITE / "policy.json", plan, path)
        task = guard.read(path)
        backend = Replay(folder, task)
        Session(folder, task, receipt, "offline_replay", clock=lambda: backend.now).run(backend)
        output = tmp_path / "follow.zip"
        ZipBundles().export(folder, output, target=TARGET)
        with pytest.raises(InputError) as orphan:
            bench.create(output, "Detached")
        assert orphan.value.code == "follow_up_mismatch"
        with pytest.raises(InputError) as missing:
            bench.append(
                cid, 3, output, relation="supplement", source_run_id=rid, reason="Missing handoff"
            )
        assert missing.value.code == "follow_up_mismatch"
        items = tuple(
            Assessment(item=i, status="covered", reason="Present")
            for i, _ in enumerate(review.plan.streams)
        )
        new = bench.append(
            cid,
            3,
            output,
            relation="supplement",
            source_run_id=rid,
            reason="Supplement",
            handoff=Handoff(actor="Operator", review_version=3, items=items),
        )
        assert new.revisions[-1].material.capture.follow_up.run_id == rid
        assert bench.verify(cid) == new

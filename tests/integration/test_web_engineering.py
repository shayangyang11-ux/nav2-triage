"""Exercise immutable case binding and patch decisions through a real local session."""

import asyncio
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError
from nav2_triage.application.workbench.engineering import Project, ReviewCommand
from nav2_triage.application.workbench.source_review import BoundSample, InquirySettings, Modules
from nav2_triage.bootstrap import local_engineering, local_runtime
from nav2_triage.interfaces.http.app import create_app
from scripts import engineering_catalog, make_project_example

ORIGIN = "http://127.0.0.1:8765"


def test_registered_demo_and_review_binding(tmp_path, monkeypatch):
    engineering_catalog.demo(tmp_path)
    path = tmp_path / "desk.sqlite"
    config = tmp_path / "project.json"
    service = local_engineering(path, config)
    rt = local_runtime(path)
    app = create_app(rt, port=8765, code="demo", engineering=service)

    async def exercise():
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url=ORIGIN + "/api/v1/",
                headers={"Origin": ORIGIN},
            ) as client,
        ):
            cid = rt.bench.repository.recent(1).cases[0].case_id
            detail = rt.queue.detail(cid)
            rid = detail.selected_run_id
            base = f"cases/{cid}/runs/{rid}/engineering"
            assert (await client.get(base)).status_code == 401
            ticket = await client.post("session", headers={"Authorization": "Bearer demo"})
            initial = (await client.get(base)).json()
            assert initial["stage"] == "ready"
            main = initial["inquiry"]["primary"]
            other = initial["inquiry"]["comparison"]
            assert main["site"]["stamp_line"] == 17 and main["next_check"] == "pair_input_output"
            assert other["next_check"] == "confirm_deployment" and not other["tools"]
            assert other["site"] is None and other["event"] == main["event"]
            assert not (service.output / rid).exists()
            assert (await client.get(base.replace(cid, "0" * 32))).status_code == 404
            headers = {"If-Match": f'"{detail.case.version}"'}
            assert (await client.post(base + "/prepare", headers=headers)).status_code == 403
            client.headers["X-CSRF-Token"] = ticket.json()["csrf_token"]
            assert (
                await client.post(base + "/prepare", headers={"If-Match": '"1"'})
            ).status_code == 412
            assert (
                await client.post(base + "/prepare", headers=headers, json={"repository": "."})
            ).status_code == 422
            panel = (
                (await client.post(base + "/prepare", headers=headers)).raise_for_status().json()
            )
            assert panel["catalog"] == "linked"
            assert panel["inquiry"] == initial["inquiry"] and not panel["superseded"]
            assert [
                sum(row["observed"]["status"] != "passed" for row in item["gate"]["checks"])
                for item in panel["versions"]
            ] == [0, 6, 2]
            assert (await client.post(base + "/prepare", headers=headers)).json() == panel
            patch = panel["patch"]
            for field in ("monitor_id", "scan_id"):
                evidence = await client.get(f"runs/{rid}/evidence/{patch[field]}")
                assert evidence.json()["run_id"] == rid
            body = {
                "expected": patch["review_id"],
                "state": patch["state"],
                "reviewer": "reviewer-1",
                "decision": "approve",
                "confirmed_clock": True,
            }

            async def decide(data):
                return await client.post(base + "/decision", headers=headers, json=data)

            assert (await decide(body)).json()["code"] == "patch_clock"
            with monkeypatch.context() as missing:
                missing.setattr(
                    "nav2_triage.adapters.storage.git_project.shutil.which", lambda name: None
                )
                archive = (await client.get(base)).raise_for_status().json()
                assert archive["source_error"] == "missing_git"
                assert archive["patch"] == patch and archive["writable"]
                assert not archive["versions"] and not archive["inquiry"]
                assert archive["catalog"] == "inactive"
                assert (await client.post(base + "/prepare", headers=headers)).json()[
                    "code"
                ] == "missing_git"
            assert (await client.get(base)).json() == panel
            body.update(decision="reject", confirmed_clock=False)
            assert (await decide(body | {"path": "/tmp"})).status_code == 422
            assert (await decide(body | {"expected": "f" * 64})).json()["code"] == "patch_identity"
            rejected = (await decide(body)).raise_for_status().json()
            assert rejected["patch"]["history"][0]["decision"] == "reject"
            assert not rejected["versions"]
            assert (await decide(body)).json()["code"] == "patch_changed"
            assert rt.queue.detail(cid) == detail
            folder = service.output / rid
            assert (folder / "decision/active.py").read_bytes() == (
                folder / "baseline.py"
            ).read_bytes()
            (folder / "change.patch").write_text("changed")
            assert (await client.get(base)).json()["code"] == "patch_integrity"

    asyncio.run(exercise())
    (tmp_path / "catalog.json").write_text("{}")
    with pytest.raises(StoreError, match="digest"):
        local_engineering(path, config)


def test_readback_conflict_and_cross_module_gate(tmp_path):
    path = tmp_path / "local.sqlite"
    root = tmp_path / "robot"
    make_project_example.create(root, modules=True)
    settings = tmp_path / "project.json"
    project = Project(
        repository="robot",
        revision="publisher",
        launch="launch/monitor.launch.xml",
        sources=("src/scan_bridge.py",),
        inquiry=InquirySettings(),
    )
    settings.write_text(project.model_dump_json())
    rt = local_runtime(path)
    service = local_engineering(path, settings)
    with rt.queue.owner(False):
        cid = rt.bench.create(Path("examples/configuration/single.json"), "local").case_id
        d = rt.queue.detail(cid)
        rt.queue.admit("start", d.current_revision_id, d.case.version, "new", None)
        rt.execute(rt.queue.claim())
        d = rt.queue.detail(cid)
        args = (rt, cid, d.selected_run_id, d.case.version)
        primary = service.panel(*args[:3]).inquiry.primary
        from nav2_triage.application.monitor_readback import MonitorReadback

        sample = MonitorReadback.model_validate_json(
            Path("examples/configuration/runtime/py-readback.json").read_bytes()
        )

        def active(pin):
            config = InquirySettings(readback=BoundSample(input_sha256=pin, sample=sample))
            return replace(service, project=project.model_copy(update={"inquiry": config}))

        with pytest.raises(InputError, match="another case"):
            active("0" * 64).panel(*args)
        conflict = active(primary.input_sha256)
        held = conflict.panel(*args)
        assert not held.patch and not held.versions and not service.output.exists()
        assert held.inquiry.primary.next_check == "confirm_deployment"
        assert not held.inquiry.primary.site and not held.inquiry.primary.tools
        names = ("bridge", "routing", "clock", "original", "diagnostics")
        modules = Modules(root="src", names=tuple("sensor." + n for n in names))
        for branch, result in [
            ("split-cache", "pair_input_output"),
            ("split-original", "inspect_upstream"),
        ]:
            split = project.model_copy(
                update=dict(
                    revision=branch,
                    sources=tuple(f"src/sensor/{n}.py" for n in names),
                    inquiry=InquirySettings(modules=modules),
                )
            )
            panel = replace(service, project=split).panel(*args)
            assert not panel.patch
            assert panel.inquiry.primary.next_check == result
            assert len(panel.inquiry.primary.path) == 3
        card = service.panel(*args).patch
        with pytest.raises(InputError, match="another case"):
            active("0" * 64).panel(*args[:3])
        assert conflict.panel(*args[:3]).superseded
        approve = ReviewCommand(
            expected=card.review_id,
            state=card.state,
            reviewer="qa",
            decision="approve",
            confirmed_clock=True,
        )
        with pytest.raises(InputError, match="Configured source"):
            conflict.panel(*args, approve)
        rejected = conflict.panel(
            *args, approve.model_copy(update={"decision": "reject", "confirmed_clock": False})
        )
        assert rejected.patch.history[-1].decision == "reject"


def test_isolated_review_requires_confirmation_and_preserves_withdrawal(tmp_path):
    make_project_example.create(tmp_path / "repo")
    config = tmp_path / "project.json"
    config.write_text(
        Project(
            repository="repo",
            revision="publisher",
            launch="launch/monitor.launch.xml",
            sources=("src/scan_bridge.py",),
        ).model_dump_json()
    )
    path = tmp_path / "desk.sqlite"
    rt = local_runtime(path)
    service = local_engineering(path, config)
    with rt.queue.owner(False):
        cid = rt.bench.create(Path("examples/configuration/single.json"), "Stop").case_id

        def investigate(key):
            d = rt.queue.detail(cid)
            rt.queue.admit("start", d.current_revision_id, d.case.version, key, None)
            rt.execute(rt.queue.claim())
            return rt.queue.detail(cid)

        d = investigate("initial")
        rid = d.selected_run_id
        args = (rt, cid, rid, d.case.version)
        card = service.panel(*args).patch
        approve = ReviewCommand(
            expected=card.review_id, state=card.state, reviewer="qa", decision="approve"
        )
        with pytest.raises(InputError, match="clock"):
            service.panel(*args, approve)
        confirmed = approve.model_copy(update={"confirmed_clock": True})
        changed = replace(
            service, project=service.project.model_copy(update={"revision": "overrides"})
        )
        assert changed.panel(*args[:3]).superseded
        with pytest.raises(InputError, match="Configured source"):
            changed.panel(*args, confirmed)
        offline = replace(
            service,
            repository=tmp_path / "unavailable",
            project=service.project.model_copy(update={"inquiry": InquirySettings()}),
        )
        with pytest.raises(InputError) as unavailable:
            offline.panel(*args, confirmed)
        assert unavailable.value.code == "invalid_repository"
        saved = offline.panel(*args[:3])
        assert saved.patch == card and not saved.superseded
        assert saved.source_error == "invalid_repository"
        approved = service.panel(*args, confirmed)
        assert approved.catalog == "absent"
        assert approved.patch.history[0].decision == "approve"
        archive = offline.panel(*args[:3])
        assert archive.source_error == "invalid_repository"
        assert archive.patch == approved.patch and not archive.versions
        withdraw = ReviewCommand(
            expected=card.review_id, state=approved.patch.state, reviewer="qa", decision="withdraw"
        )
        assert offline.panel(*args, withdraw).patch.history[-1].decision == "withdraw"
        diff = service.output / rid / "change.patch"
        original = diff.read_bytes()
        diff.write_text("changed")
        with pytest.raises(InputError) as damaged:
            offline.panel(*args[:3])
        assert damaged.value.code == "patch_integrity"
        diff.write_bytes(original)
        d2 = investigate("next")
        assert not service.panel(rt, cid, rid).writable
        with pytest.raises(InputError, match="latest"):
            service.panel(rt, cid, rid, d2.case.version, withdraw)

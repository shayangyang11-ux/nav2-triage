"""Exercise immutable case binding and patch decisions through a real local session."""

import asyncio
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError
from nav2_triage.application.workbench.engineering import Project, ReviewCommand
from nav2_triage.bootstrap import local_engineering, local_runtime
from nav2_triage.interfaces.http.app import create_app
from scripts import engineering_catalog, make_project_example

ORIGIN = "http://127.0.0.1:8765"


def test_registered_demo_and_review_binding(tmp_path):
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
            assert (await client.get(base)).json()["stage"] == "ready"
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
            body.update(decision="reject", confirmed_clock=False)
            assert (await decide(body | {"path": "/tmp"})).status_code == 422
            assert (await decide(body | {"expected": "f" * 64})).json()["code"] == "patch_identity"
            assert (await decide(body)).json()["patch"]["history"][0]["decision"] == "reject"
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
        approved = service.panel(*args, approve.model_copy(update={"confirmed_clock": True}))
        assert approved.catalog == "absent"
        assert approved.patch.history[0].decision == "approve"
        offline = replace(service, repository=tmp_path / "unavailable")
        withdraw = ReviewCommand(
            expected=card.review_id, state=approved.patch.state, reviewer="qa", decision="withdraw"
        )
        assert offline.panel(*args, withdraw).patch.history[-1].decision == "withdraw"
        d2 = investigate("next")
        assert not service.panel(rt, cid, rid).writable
        with pytest.raises(InputError, match="latest"):
            service.panel(rt, cid, rid, d2.case.version, withdraw)

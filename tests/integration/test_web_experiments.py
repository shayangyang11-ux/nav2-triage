"""Real authenticated workbench and sandbox, isolated in a disposable workspace."""

import asyncio
import json
from threading import Event

import httpx
import pytest

from nav2_triage.bootstrap import local_runtime
from nav2_triage.interfaces.http.app import create_app
from scripts.accept_capture import run

ORIGIN = "http://127.0.0.1:8765"


def test_operator_approval_run_receipt_and_restart(tmp_path, monkeypatch):
    root = tmp_path / "trial"
    run(root)
    receipt = json.loads((root / "experiment.json").read_text())
    req = receipt["plan"]["request"]
    cid, rid = req["case_id"], req["run_id"]
    base = f"cases/{cid}/runs/{rid}/experiments"
    runtime = local_runtime(root / "workbench.sqlite")
    app = create_app(runtime, port=8765, code="trial")

    async def exercise():
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url=ORIGIN + "/api/v1/",
                headers={"Origin": ORIGIN},
            ) as client,
        ):
            assert (await client.get(base)).status_code == 401
            token = (
                await client.post("session", headers={"Authorization": "Bearer trial"})
            ).json()["csrf_token"]
            history = (await client.get(base)).raise_for_status().json()
            assert history["experiments"] == [receipt]
            v = req["version"]
            preview = (
                (await client.get(base + f"/preview?version={v}&tick_ms=20"))
                .raise_for_status()
                .json()
            )
            assert preview["review"]["stage"] == "proposal"
            digest = preview["review"]["plan_sha256"]
            body = {"tick_ms": 20, "plan_sha256": digest}
            headers = {"If-Match": f'"{v}"', "Idempotency-Key": "approve-01"}
            assert (await client.post(base, json=body, headers=headers)).status_code == 403
            client.headers["X-CSRF-Token"] = token
            assert (
                await client.post(base, json=body | {"path": "bad"}, headers=headers)
            ).status_code == 422
            assert (
                await client.post(base, json=body | {"tick_ms": 10}, headers=headers)
            ).status_code == 412
            assert (
                await client.post(base, json=body, headers=headers | {"If-Match": '"1"'})
            ).status_code == 412

            async def admit(key):
                return (
                    (await client.post(base, json=body, headers=headers | {"Idempotency-Key": key}))
                    .raise_for_status()
                    .json()
                )

            job = await admit("approve-01")
            assert job == await admit("approve-01") and job["status"] == "queued"
            url = base + "/" + job["experiment_id"]
            pending = (await client.get(url)).json()
            assert pending["operations"] == ["run", "cancel"]
            assert pending["attempt_limit"] == 2
            assert (
                pending["feedback"] is None
                and pending["navigation"] is None
                and "inspect_hypothesis_review" not in pending["review"]["results"]
            )
            assert pending["comparison"] is None and pending["patterns"] is None
            assert "inspect_timing_patterns" not in pending["review"]["results"]
            control = {"If-Match": '"1"', "X-Plan-SHA256": digest}
            assert (await client.get(url.replace(cid, "0" * 32))).status_code == 404
            assert (await client.get(url.replace(rid, "0" * 32))).status_code == 404
            assert (await client.get(url + "/report")).status_code == 409
            assert (
                await client.post(url + "/run", headers=control | {"X-Plan-SHA256": "0" * 64})
            ).status_code == 412
            result = (await client.post(url + "/run", headers=control)).raise_for_status().json()
            assert result["status"] == "completed" and result["result"]["ticks"] == 41
            assert (await client.post(url + "/run", headers=control)).status_code == 412
            panel = (await client.get(url)).json()
            assert panel["operations"] == []
            assert panel["review"]["stage"] == "receipt"
            assert panel["comparison"]["baseline"] == result["result"]
            assert panel["comparison"]["blackout"]["stale_ticks"] == 15
            assert panel["comparison"]["removed_ticks"] == 25
            assert "inspect_repeat_control" in panel["review"]["results"]
            feedback = panel["feedback"]
            assert panel["navigation"]["basis"] == feedback
            assert panel["navigation"]["approval"] == "operator_only"
            assert feedback["run_id"] == rid and feedback["experiment_id"] == job["experiment_id"]
            assert feedback["assessment"] == "supported" and feedback["reason"] == "repeat_cleared"
            assert feedback["anchor"] == preview["plan"]["anchor"]
            assert feedback["origin"] == "experiment_probe" and feedback["stop"] == "await_operator"
            assert (
                feedback["offset_ns"] == "395000000" and feedback["adjusted_age_ns"] == "85000000"
            )
            assert (await client.get(url)).json()["feedback"] == feedback
            assert "假设复核 · 支持" in (await client.get(url + "/report")).text
            timing = panel["patterns"]
            assert timing["plan_sha256"] == digest and timing["ticks"] == 41
            (group,) = timing["groups"]
            assert group["pattern"] == "repeated_header" and group["ticks"] == 25
            assert group["first"] == {
                "offset_ns": "320000000",
                "age_ns": "510000000",
                "since_arrival_ns": "40000000",
                "age_at_arrival_ns": "470000000",
            }
            assert "超时现象分解" in (await client.get(url + "/report")).text
            assert "减少 25 个超时检查点" in (await client.get(url + "/report")).text
            assert "扫描消息时效" in (await client.get(url + "/report")).text
            assert (await client.get(url + "/plot")).text.count("<polyline") == 2
            assert (await client.get(base)).json()["experiments"][0] == result
            assert (await client.get(f"cases/{cid}")).json()["case"]["version"] == v
            # A lost owner cannot be silently replaced. Recovery and retry are separate.
            lost = (await admit("lost-owner"))["experiment_id"]
            orphan = base + "/" + lost

            def crash(data, cancelled, *, expected):
                raise SystemExit(73)

            with monkeypatch.context() as m:
                m.setattr(runtime.experiments.runner, "execute", crash)
                with pytest.raises(SystemExit):
                    runtime.experiments.run(lost)
            stale = control | {"If-Match": '"2"'}
            recovered = (
                (await client.post(orphan + "/recover", headers=stale)).raise_for_status().json()
            )
            assert recovered["status"] == "interrupted" and recovered["attempts"] == 1
            assert (await client.get(orphan)).json()["operations"] == ["resume", "cancel"]
            assert (await client.post(orphan + "/resume", headers=stale)).status_code == 412
            resumed = (
                (await client.post(orphan + "/resume", headers=control | {"If-Match": '"3"'}))
                .raise_for_status()
                .json()
            )
            assert resumed["status"] == "completed" and resumed["attempts"] == 2
            # Hold the runner open so another HTTP request can cancel before publication.
            entered = Event()

            def pause(data, cancelled, *, expected):
                entered.set()
                for _ in range(100):
                    if cancelled():
                        return None
                    Event().wait(0.02)
                raise AssertionError("Cancellation not visible")

            monkeypatch.setattr(runtime.experiments.runner, "execute", pause)
            target = base + "/" + (await admit("approve-02"))["experiment_id"]
            task = asyncio.create_task(client.post(target + "/run", headers=control))
            assert await asyncio.to_thread(entered.wait, 3)
            running = (await client.get(target)).json()
            assert running["experiment"]["status"] == "running"
            assert running["operations"] == ["recover", "cancel"]
            live = control | {"If-Match": '"2"'}
            assert (await client.post(target + "/recover", headers=live)).status_code == 503
            assert (await client.post(target + "/cancel", headers=live)).json()[
                "status"
            ] == "cancelling"
            assert (await task).json()["status"] == "cancelled"
            return job["experiment_id"]

    identity = asyncio.run(exercise())
    reopened = local_runtime(root / "workbench.sqlite")
    assert reopened.experiments.status(identity).status == "completed"

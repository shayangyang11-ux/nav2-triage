"""Local command retries, job/run atomicity, crash boundaries and event replay."""

import asyncio
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from threading import Event

import httpx
import pytest

from nav2_triage.adapters.models.scripted import ScriptedModel, choose
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.adapters.storage.cases import CaseStore
from nav2_triage.adapters.storage.job_runs import BoundStore
from nav2_triage.adapters.storage.jobs import JobStore
from nav2_triage.adapters.storage.packages import LocalPackages
from nav2_triage.application.history import Archive
from nav2_triage.application.investigate import Investigator, Limits
from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError
from nav2_triage.application.tools import Checks
from nav2_triage.application.workbench.cases import Workbench
from nav2_triage.application.workbench.jobs import Runtime
from nav2_triage.interfaces.http.app import create_app

FIRST = Path(__file__).resolve().parents[2] / "examples/investigation/tf.json"
ORIGIN = "http://127.0.0.1:8765"


@pytest.fixture
def workspace(tmp_path):
    path = tmp_path / "work.sqlite"
    reader = McapReader()
    bench = Workbench(CaseStore(path), LocalPackages(path), reader)
    case = bench.create(FIRST, "Navigation stop")
    queue = JobStore(path)
    investigator = Investigator(reader, ScriptedModel())
    return Runtime(queue, bench, lambda i: Archive(investigator, queue.bound(i), choose)), case


def test_http_submission_and_reconnect(workspace):
    runtime, case = workspace
    api = create_app(runtime, port=8765, code="one-time", upgrade=True)

    async def scenario():
        async with (
            api.router.lifespan_context(api),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=api),
                base_url=ORIGIN + "/api/v1/",
                headers={"Origin": ORIGIN},
            ) as client,
        ):
            assert (await client.get("cases")).status_code == 401
            login = {"Authorization": "Bearer one-time"}
            token = await client.post("session", headers=login)
            assert token.status_code == 200, token.text
            assert (await client.post("session", headers=login)).status_code == 401
            assert (await client.get("cases", headers={"Host": "other"})).status_code == 403
            assert (await client.get("openapi.json")).status_code == 200
            detail = await client.get("cases/" + case.case_id)
            target = "revisions/" + detail.json()["current_revision_id"] + "/runs"
            headers = {"If-Match": detail.headers["etag"], "Idempotency-Key": "start-1"}
            assert (await client.post(target, headers=headers)).status_code == 403
            client.headers["X-CSRF-Token"] = token.json()["csrf_token"]
            assert (
                await client.post(target, headers={**headers, "Origin": "https://invalid"})
            ).status_code == 403
            result = await client.post(target, headers=headers, json={})
            assert result.status_code == 202, result.text
            job_id = result.json()["job_id"]
            for _ in range(200):
                job = (await client.get("jobs/" + job_id)).json()
                if job["status"] not in ("queued", "running", "preflight"):
                    break
                await asyncio.sleep(0.025)
            assert job["status"] == "completed", job
            assert (await client.post(target, headers=headers)).json()["job_id"] == job_id
            assert (
                await client.post(target, headers=headers, json={"limits": {"steps": 1}})
            ).status_code == 409
            assert (
                await client.post(target, headers={**headers, "Idempotency-Key": "stale"})
            ).status_code == 412
            assert len((await client.get("jobs")).json()["jobs"]) == 1
            rid = job["run_id"]
            current = (await client.get("cases/" + case.case_id)).json()
            assert current["selected_run_id"] == rid
            snapshot = (await client.get("runs/" + rid)).json()
            assert snapshot["seq"] == len(snapshot["events"])
            events = f"runs/{rid}/events"
            tail = await client.get(events + "?after=0", headers={"Last-Event-ID": "3"})
            assert tail.headers["content-type"].startswith("text/event-stream")
            data = [
                json.loads(x[6:])["event"] for x in tail.text.splitlines() if x.startswith("data: ")
            ]
            assert data == snapshot["events"][3:]
            assert (await client.get(events, params={"after": snapshot["seq"]})).status_code == 204
            assert (await client.get(events, params={"after": 99999})).status_code == 409
            assert (
                await client.post("jobs/" + job_id + "/cancel", headers={"Idempotency-Key": "late"})
            ).json()["status"] == "completed"

    asyncio.run(scenario())


def test_cancel_queued_and_recover_preflight(workspace):
    runtime, case = workspace
    q = runtime.queue
    revision = case.revisions[0].revision_id
    with pytest.raises(StoreError, match="upgrade"), q.owner(False):
        pass
    with q.owner(True):
        with closing(sqlite3.connect(str(q.path) + ".v2.bak")) as db:
            assert db.execute("PRAGMA user_version").fetchone() == (2,)
        with pytest.raises(StoreError, match="owns"), q.owner(False):
            pass
        job = q.admit("start", revision, 1, "a", Limits())
        with pytest.raises(InputError, match="pending"):
            q.admit("start", revision, 1, "b", Limits())
        assert q.cancel_job(job.job_id, "cancel").run_id is None
        assert q.claim() is None
        next_job = q.admit("start", revision, 1, "b", Limits())
        first = q.claim()
    with q.owner(False):
        item = q.claim()
        assert item.reserved_id == first.reserved_id
        q.cancel_job(next_job.job_id, "c")
        runtime.execute(item)
        assert q.get_job(next_job.job_id).status == "cancelled"
        assert not q.history().runs


def test_cancel_running_rejects_late_receipt(workspace, monkeypatch):
    runtime, case = workspace
    q = runtime.queue
    entered, release = Event(), Event()
    original = Checks.clock

    def pause(self):
        entered.set()
        release.wait(5)
        return original(self)

    monkeypatch.setattr(Checks, "clock", pause)
    with runtime.serve(True):
        job = runtime.submit("start", case.revisions[0].revision_id, 1, "active")
        try:
            assert entered.wait(5)
            rid = q.get_job(job.job_id).run_id
            assert q.cancel_job(job.job_id, "x").status == "cancelled"
            snapshot = q.snapshot(rid)
            assert snapshot.events[-1].kind == "cancelled"
        finally:
            release.set()
    assert q.snapshot(rid) == snapshot
    assert q.detail(case.case_id).selected_run_id is None


def test_resume_keeps_budget_and_prevents_double_binding(workspace, monkeypatch):
    runtime, case = workspace
    q = runtime.queue
    original = BoundStore.save

    class Crash(BaseException):
        pass

    def stop(self, state, seq, evidence=()):
        original(self, state, seq, evidence)
        if state.journal.events[-1].kind == "intent":
            raise Crash

    with q.owner(True), monkeypatch.context() as patches:
        patches.setattr(BoundStore, "save", stop)
        first = q.admit("start", case.revisions[0].revision_id, 1, "a", Limits(tokens=59000))
        with pytest.raises(Crash):
            runtime.execute(q.claim())
        rid = q.get_job(first.job_id).run_id
        prior = q.snapshot(rid)
    with q.owner(False):
        assert q.get_job(first.job_id).status == "interrupted"
        assert q.events(rid, prior.seq) == ((), "interrupted")
        with pytest.raises(StoreError, match="service"):
            CaseStore(q.path).cancel(rid)
        second = q.admit("resume", rid, 2, "b", None)
        assert second.job_id != first.job_id and second.run_id == rid
        with pytest.raises(InputError, match="latest"):
            q.cancel_job(first.job_id, "cancel-old")
        runtime.execute(q.claim())
        final = q.snapshot(rid)
        assert final.limits == prior.limits
        assert final.events[: prior.seq] == prior.events
        assert final.events[prior.seq].kind == "redispatch"
        assert final.status in ("completed", "failed")
        assert q.get_job(second.job_id).status == final.status
        assert len(q.detail(case.case_id).case.revisions[0].runs) == 1

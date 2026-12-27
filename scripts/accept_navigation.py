"""Opt-in real Jazzy run through the authenticated ASGI API. Requires developer dependencies."""

import argparse
import asyncio
import json
import time
from pathlib import Path

import httpx

from nav2_triage.bootstrap import local_runtime
from nav2_triage.interfaces.http.app import create_app

ROOT = Path(__file__).resolve().parents[1]


async def exercise(folder, interrupt=False, guided=False):
    receipt = json.loads((folder / "experiment.json").read_text(encoding="utf8"))
    req = receipt["plan"]["request"]
    path = f"cases/{req['case_id']}/runs/{req['run_id']}/experiments/{receipt['experiment_id']}/navigation"
    host = local_runtime(folder / "workbench.sqlite", navigation_root=ROOT)
    app = create_app(host, port=8765, code="trial")
    origin = "http://127.0.0.1:8765"
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=origin + "/api/v1/",
            headers={"Origin": origin},
        ) as client,
    ):
        token = (
            (await client.post("session", headers={"Authorization": "Bearer trial"}))
            .raise_for_status()
            .json()["csrf_token"]
        )
        client.headers["X-CSRF-Token"] = token

        async def read():
            return (await client.get(path)).raise_for_status().json()

        async def act(op, view):
            headers = {
                "If-Match": '"' + str((view["job"] or {}).get("sequence", 0)) + '"',
                "X-Plan-SHA256": view["guided_sha256" if op == "guide" else "plan_sha256"],
            }
            return (await client.post(path + "/" + op, headers=headers)).raise_for_status().json()

        initial = await read()
        if not initial["job"]:
            await act("guide" if guided else "approve", initial)
        deadline = time.monotonic() + 525
        last = 0
        while time.monotonic() < deadline:
            view = await read()
            job = view["job"]
            state = job["state"]
            if job["sequence"] != last:
                print(state, job["attempts"], job["issue"], flush=True)
                last = job["sequence"]
            if state == "needs_evidence":
                raise RuntimeError("Planner requested evidence")
            if state == "completed":
                if guided:
                    assert (
                        len(job["decisions"]) == 3
                        and job["plan"]["advisor"]["provider"] == "offline"
                    )
                for n in (1, 2):
                    page = (await client.get(path + f"/rounds/{n}")).raise_for_status()
                    assert "Gazebo" in page.text
                (folder / "campaign.json").write_text(
                    json.dumps(job, indent=2) + "\n", encoding="utf8"
                )
                print(job["finding"])
                if job["finding"]["assessment"] != "consistent":
                    raise RuntimeError("No corroboration")
                return
            if interrupt and state == "running" and job["attempts"] == [1, 0]:
                await asyncio.sleep(7)
                await act("pause", await read())
            if state == "paused" and interrupt and job["issue"] == "operator_interrupt":
                await act("resume", view)
                interrupt = False
            elif state in ("cancelled", "failed", "paused"):
                raise RuntimeError(job["issue"])
            await asyncio.sleep(0.7)
        raise TimeoutError("Campaign deadline")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--interrupt", action="store_true")
    parser.add_argument("--guided", action="store_true")
    args = parser.parse_args()
    asyncio.run(exercise(args.workspace, args.interrupt, args.guided))

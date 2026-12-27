"""Exercise the browser contract against a fresh, local workspace."""

import asyncio
import json
from pathlib import Path

import httpx

from nav2_triage.bootstrap import local_runtime
from nav2_triage.interfaces.http.app import create_app

EXAMPLE = Path(__file__).resolve().parents[2] / "examples/transforms"
ORIGIN = "http://127.0.0.1:8765"


def test_upload_and_evidence_contract(tmp_path):
    runtime = local_runtime(tmp_path / "empty.sqlite")
    api = create_app(runtime, port=8765, code="initial")

    async def exercise():
        async with (
            api.router.lifespan_context(api),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=api),
                base_url=ORIGIN + "/api/v1/",
                headers={"Origin": ORIGIN},
            ) as client,
        ):
            manifest = json.loads((EXAMPLE / "covered.json").read_bytes())
            files = {
                "manifest": ("covered.json", json.dumps(manifest)),
                "recording": ("motion.mcap", (EXAMPLE / "motion.mcap").read_bytes()),
                "parameters": ("shift.yaml", (EXAMPLE / "shift.yaml").read_bytes()),
            }
            assert (await client.post("imports", files=files)).status_code == 401
            token = await client.post("session", headers={"Authorization": "Bearer initial"})
            client.headers["X-CSRF-Token"] = token.json()["csrf_token"]
            escape = files | {
                "manifest": ("bad.json", json.dumps(manifest | {"recording": "../motion.mcap"}))
            }
            assert (await client.post("imports", files=escape)).json()["code"] == "invalid_path"
            preview = (await client.post("imports", files=files)).raise_for_status().json()
            assert (await client.get("cases")).json()["cases"] == []
            key = preview["import_id"]
            cmd = {
                "title": "New case",
                "bundle_id": preview["material"]["bundle_id"],
                "import_id": key,
            }
            headers = {"Idempotency-Key": key}
            case = (await client.post("cases", headers=headers, json=cmd)).raise_for_status().json()
            assert (await client.post("cases", headers=headers, json=cmd)).json() == case
            assert (
                await client.post("cases", headers=headers, json=cmd | {"title": "changed"})
            ).status_code == 409
            revision = case["revisions"][0]["revision_id"]
            job = (
                (
                    await client.post(
                        f"revisions/{revision}/runs",
                        headers={"Idempotency-Key": "run", "If-Match": '"1"'},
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
            base = "runs/" + job["run_id"]
            ts = (await client.get(base + "/timeline")).raise_for_status().json()
            assert len(ts["records"]) == 81
            evidence = (
                (await client.get(base + "/evidence/" + ts["focus_id"])).raise_for_status().json()
            )
            assert evidence["role"] == "output" and evidence["sample"]["log_ns"] == "2000000000"
            assert (await client.get(base + "/evidence/" + "a" * 64)).status_code == 404
            assert (await client.get(base + "/timeline?metric=invalid")).status_code == 422

    asyncio.run(exercise())

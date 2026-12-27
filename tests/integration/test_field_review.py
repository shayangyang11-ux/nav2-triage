"""Check a declared event against motion evidence without giving labels to the investigator."""

import asyncio
import json
from dataclasses import replace

import httpx
import pytest
from pydantic import ValidationError

from nav2_triage.adapters.recording import samples
from nav2_triage.application.field import check_field
from nav2_triage.application.ports import InputError
from nav2_triage.application.report import Report
from nav2_triage.bootstrap import local_runtime
from nav2_triage.domain.field import FieldContext
from nav2_triage.domain.incident import Window
from nav2_triage.interfaces.http.app import create_app
from scripts.replay_field import prepare


def test_reference_is_blind_and_export_roundtrips(tmp_path):
    source = prepare(tmp_path / "data")
    ctx = source.context
    runtime = local_runtime(tmp_path / "field.sqlite")
    bench, q = runtime.bench, runtime.queue

    def investigate(archive, key):
        case = bench.create(archive, key)
        q.admit("start", case.revisions[0].revision_id, 1, key, None)
        runtime.execute(q.claim())
        run = q.detail(case.case_id).selected_run_id
        return case, bench.report(case.case_id, run, runtime.archive(None))

    with q.owner(False):
        case, report = investigate(source, "agree")
        assert report.capture.messages == 78
        assert report.diagnosis.decision.reason == "invalid_source_with_stale_scan"
        assert report.field_check.comparison == "agrees"
        assert "offline_replay" in report.field_check.cautions
        assert report.field_check.onset_ns == "2100000000"
        assert any(
            e.evidence_id == report.field_check.evidence_id
            and e.role == "odometry"
            and e.sample.log_ns == "2100000000"
            for e in report.snapshot.evidence
        )
        assert Report.model_validate_json(report.model_dump_json()) == report
        out = tmp_path / "output"
        bench.export(case.case_id, 1, out)
        assert FieldContext.model_validate_json((out / "context.json").read_bytes()) == ctx
        assert "reference_id" not in (out / "manifest.json").read_text(encoding="utf-8")
        assert (
            bench.preview(replace(source, path=out / "capture.zip")) == case.revisions[0].material
        )
        contrary = ctx.model_copy(
            update={"reference": ctx.reference.model_copy(update={"motion": "moving"})}
        )
        other, conflict = investigate(replace(source, context=contrary), "conflict")
        assert conflict.field_check.comparison == "conflicts"
        assert conflict.snapshot.input_sha256 == report.snapshot.input_sha256
        assert conflict.diagnosis.decision == report.diagnosis.decision
        assert other.revisions[0].material.bundle_id != case.revisions[0].material.bundle_id
        forged = json.loads(report.model_dump_json())
        forged["field_check"]["comparison"] = "conflicts"
        with pytest.raises(ValidationError, match="Motion comparison"):
            Report.model_validate_json(json.dumps(forged))
        _, unbound = investigate(
            replace(
                source, context=ctx.model_copy(update={"observation_header_on_log_clock": False})
            ),
            "unknown-clock",
        )
        assert unbound.diagnosis.decision.verdict != "mechanism_supported"
        for changes in (
            {"origin": "recovery", "state": "partial"},
            {"findings": ("middleware_loss:/demo/odom",)},
        ):
            result = check_field(
                report.capture.model_copy(update=changes), report.snapshot, report.diagnosis
            )
            assert result.comparison == "insufficient" and result.onset_ns is None


def test_bad_field_scope_does_not_publish(tmp_path):
    source = prepare(tmp_path / "data")
    bench = local_runtime(tmp_path / "field.sqlite").bench
    for changes, code in (
        ({"archive_sha256": "a" * 64}, "context_mismatch"),
        ({"history_ns": "620000001"}, "window_outside_capture"),
        ({"window": Window(start_ns="1600000000", end_ns="3000000000")}, "window_outside_capture"),
        ({"window": Window(start_ns="1600000001", end_ns="1600000002")}, "empty_window"),
    ):
        with pytest.raises(InputError) as err:
            bench.create(
                replace(source, context=source.context.model_copy(update=changes)), "Invalid"
            )
        assert err.value.code == code
    assert not list((tmp_path / "field.sqlite.assets").iterdir())


def test_long_capture_can_be_narrowed_before_confirmation(tmp_path, monkeypatch):
    source = prepare(tmp_path / "data")
    monkeypatch.setattr(samples, "MAX_SAMPLES", 76)
    runtime = local_runtime(tmp_path / "field.sqlite")
    app = create_app(runtime, port=8765, code="test")
    origin = "http://127.0.0.1:8765"

    async def exercise():
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url=origin + "/api/v1/",
                headers={"Origin": origin},
            ) as client,
        ):
            token = await client.post("session", headers={"Authorization": "Bearer test"})
            client.headers["X-CSRF-Token"] = token.json()["csrf_token"]
            pending = (
                (
                    await client.post(
                        "imports", files={"bundle": ("incident.zip", source.path.read_bytes())}
                    )
                )
                .raise_for_status()
                .json()
            )
            assert "material" not in pending and pending["capture"]["messages"] == 78
            key = pending["import_id"]
            cmd = {"import_id": key, "bundle_id": "0" * 64, "title": "Window"}
            denied = await client.post("cases", headers={"Idempotency-Key": key}, json=cmd)
            assert denied.json()["code"] == "window_limit"
            route = f"imports/{key}/context"
            data = source.context.model_dump(mode="json")
            bad = await client.post(route, json=data | {"archive_sha256": "0" * 64})
            assert bad.json()["code"] == "context_mismatch"
            preview = (await client.post(route, json=data)).raise_for_status().json()
            assert preview["import_id"] != key
            assert preview["material"]["capture"]["field_context"] == data
            assert (await client.get("imports/" + key)).status_code == 404
            cmd.update(import_id=preview["import_id"], bundle_id=preview["material"]["bundle_id"])
            case = (
                (
                    await client.post(
                        "cases", headers={"Idempotency-Key": cmd["import_id"]}, json=cmd
                    )
                )
                .raise_for_status()
                .json()
            )
            assert case["revisions"][0]["material"] == preview["material"]

    asyncio.run(exercise())

"""Rehearse a navigation incident without a ROS graph, credentials or a robot."""

import argparse
import json
from pathlib import Path

from edge import collector_guard as guard
from edge.live import run_capture
from edge.recording import Session
from nav2_triage.adapters.storage.bundles import ZipBundles
from nav2_triage.application.collector import prepare_task
from nav2_triage.application.workbench.cases import ArchiveSource
from nav2_triage.bootstrap import local_runtime
from nav2_triage.domain.field import FieldContext, MotionReference
from nav2_triage.domain.incident import Window
from nav2_triage.interfaces.report import save_report
from scripts.replay_collector import SITE, Replay


def prepare(folder: Path, *, gap: bool = False, selection=None) -> ArchiveSource:
    folder.mkdir(parents=True, exist_ok=False)
    capture = folder / "capture"
    capture.mkdir()
    task_path = capture / "task.json"
    target = SITE / "target.json"
    policy = SITE / "policy.json"
    receipt = prepare_task(SITE / "request-navigation.json", target, policy, None, task_path)
    task = guard.read(task_path)
    guard.verify_assignment(task, guard.read(policy), receipt)
    backend = Replay(capture, task, gap=gap)
    config = None
    if gap:
        # The synthetic stream lasts 1420 ms. Include the history and the sustained stop.
        config = {**guard.read(SITE / "window-gap.json"), "pre_ms": 900, "post_ms": 500}
    session = Session(
        capture, task, receipt, "offline_replay", clock=lambda: backend.now, window=config
    )
    status = run_capture(session, backend, selection)
    if status["state"] != "completed":
        raise RuntimeError("Replay did not complete")
    if gap and guard.read(capture / "quality.json")["window"]["trigger"] != "arrival_gap":
        raise RuntimeError("Expected an observation arrival gap")
    archive = folder / "incident.zip"
    bundle = ZipBundles().export(capture, archive, target=target)
    context = FieldContext(
        schema_version="field-context/v1",
        archive_sha256=bundle.archive_sha256,
        window=Window(start_ns="1600000000", end_ns=str(int(status["last_log_ns"]) + 1)),
        history_ns="600000000",
        software_version="synthetic-gap-v1" if gap else "synthetic-v1",
        observation_header_on_log_clock=True,
        source_timeout_ns="500000000",
        reference=MotionReference(source="synthetic", reference_id="A03", motion="stopped"),
    )
    (folder / "context.json").write_text(context.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return ArchiveSource(archive, expected_sha256=bundle.archive_sha256, context=context)


def demonstrate(folder: Path, *, gap: bool = False):
    source = prepare(folder, gap=gap)
    runtime = local_runtime(folder / "workbench.sqlite")
    queue, bench = runtime.queue, runtime.bench
    with queue.owner(False):
        case = bench.create(
            source, "EA-001 · 模拟接收间隔异常" if gap else "A03 · 导航停车回放复核"
        )
        queue.admit("start", case.revisions[0].revision_id, 1, "replay", None)
        runtime.execute(queue.claim())
        rid = queue.detail(case.case_id).selected_run_id
        if not rid:
            raise RuntimeError("Local investigation failed")
        report = bench.report(case.case_id, rid, runtime.archive(None))
        bench.verify(case.case_id)
        save_report(folder / "report.html", report)
        (folder / "report.json").write_text(
            report.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--gap", action="store_true", help="Simulate missing scan arrivals")
    args = parser.parse_args()
    result = demonstrate(args.output, gap=args.gap)
    print(
        json.dumps(
            {
                "mode": result.capture.mode,
                "messages": result.capture.messages,
                "decision": result.diagnosis.decision.model_dump(mode="json"),
                "field_check": result.field_check.model_dump(mode="json"),
            },
            indent=2,
        )
    )

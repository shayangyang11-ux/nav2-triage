"""Import device observations as advisory evidence linked to a local NT case."""

import argparse
import json
from pathlib import Path

from edge import collector_guard as guard
from edge.live import Selection
from evals.device_evidence import link, read_pair, require
from evals.device_view import render
from evals.edge_clips import artifact
from nav2_triage.adapters.storage.bundles import ZipBundles
from nav2_triage.application.workbench.cases import ArchiveSource
from nav2_triage.bootstrap import local_runtime
from nav2_triage.interfaces.report import render_report, save_report
from scripts.compare_edge import PIN, REFERENCE
from scripts.replay_field import prepare


def build(folder, *, capture=None, task=None, target=None, pin=None):
    archive = folder / "incident.zip"
    if capture is None:
        source = prepare(folder, gap=True, selection=Selection(REFERENCE, PIN))
        capture = folder / "capture"
        pin = guard.digest(guard.read(capture / "edge.json"))
    else:
        folder.mkdir(parents=True, exist_ok=False)
        check = ZipBundles().export(capture, archive, task=task, target=target)
        source = ArchiveSource(archive, expected_sha256=check.archive_sha256)
    check, side, window = read_pair(archive, capture / "edge.json", pin)
    require(source.expected_sha256 == check.archive_sha256)
    artifact(
        folder / "edge.json", (json.dumps(side, indent=2, sort_keys=True) + "\n").encode(), False
    )
    runtime = local_runtime(folder / "workbench.sqlite")
    with runtime.queue.owner(False):
        case = runtime.bench.create(source, f"EA-005 · {check.index.device_id} · 设备观测")
        revision = case.revisions[0]
        runtime.queue.admit("start", revision.revision_id, case.version, "device-review", None)
        runtime.execute(runtime.queue.claim())
        run = runtime.queue.detail(case.case_id).selected_run_id
        if not run:
            raise ValueError("No completed investigation")
        report = runtime.bench.report(case.case_id, run, runtime.archive(None))
        save_report(folder / "report.html", report)
        record = link(runtime.bench.verify(case.case_id), check, side, window)
        record["run_id"] = run
    publish(folder, record, check, side, False)
    return record


def publish(folder, record, check, side, verify):
    artifact(folder / "index.html", render(record, check.index, side).encode(), verify)
    artifact(
        folder / "link.json", (json.dumps(record, sort_keys=True, indent=2) + "\n").encode(), verify
    )


def verify(folder, pin):
    check, side, window = read_pair(folder / "incident.zip", folder / "edge.json", pin)
    expected = guard.read(folder / "link.json")
    require(guard.matches(expected["case_id"], r"[a-f0-9]{32}"))
    require((folder / "workbench.sqlite").is_file())
    runtime = local_runtime(folder / "workbench.sqlite")
    case = runtime.bench.verify(expected["case_id"])
    record = link(case, check, side, window)
    record["run_id"] = expected["run_id"]
    require(any(r.run_id == record["run_id"] for r in case.revisions[0].runs))
    report = runtime.bench.report(case.case_id, record["run_id"], runtime.archive(None))
    artifact(folder / "report.html", render_report(report).encode(), True)
    publish(folder, record, check, side, True)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--demo", action="store_true")
    group.add_argument("--capture", type=Path)
    group.add_argument("--verify", type=Path)
    parser.add_argument("--task", type=Path)
    parser.add_argument("--target", type=Path)
    parser.add_argument("--edge-sha256")
    parser.add_argument("--output", type=Path)
    a = parser.parse_args()
    if (
        bool(a.verify) == bool(a.output)
        or bool(a.task) != bool(a.capture)
        or bool(a.target) != bool(a.capture)
        or (a.demo and a.edge_sha256 is not None)
        or (not a.demo and not guard.matches(a.edge_sha256, guard.DIGEST))
    ):
        parser.error(
            "Use --demo --output DIR, --capture DIR --task FILE --target FILE --edge-sha256 SHA --output DIR, or --verify DIR --edge-sha256 SHA"
        )
    result = (
        verify(a.verify, a.edge_sha256)
        if a.verify
        else build(a.output, capture=a.capture, task=a.task, target=a.target, pin=a.edge_sha256)
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

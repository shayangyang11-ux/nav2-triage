"""Replay trusted corridor workspaces or the bundled fixture into bounded incident files."""

import argparse
import io
import json
from contextlib import ExitStack
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from edge.collector_guard import read
from evals.edge_clips import TOPICS, artifact
from evals.edge_retention import POLL_MS, Limits, summarize, trial
from evals.retention_view import render
from nav2_triage.adapters.experiments.navigation import LocalNavigation
from nav2_triage.application.experiments.campaign import Campaign
from nav2_triage.bootstrap import local_runtime
from nav2_triage.domain.retention import WindowConfig
from scripts.evaluate_edge import ROOT, recordings_with_odometry

DEFAULT = ROOT / "examples/collector/window-corridor.json"
DEMO_SHA = "c545be74e85af9e22c62d1ad67edcb21b1f027d1071eb56c4cd96dcbdc57ef7e"


def unpack_demo(folder):
    with (ROOT / "examples/edge/corridor.zip").open("rb") as stream:
        data = stream.read(1024**2)
    if sha256(data).hexdigest() != DEMO_SHA:
        raise ValueError("Bundled campaign checksum mismatch")
    with ZipFile(io.BytesIO(data)) as archive:
        campaign = archive.read("campaign.json")
        job = Campaign.model_validate_json(campaign)
        (folder / "campaign.json").write_bytes(campaign)
        runner = LocalNavigation(ROOT, folder / "workbench.sqlite.navigation")
        for i in range(len(job.rounds)):
            base = runner.recording_path(job, i).parent.parent
            (base / "capture").mkdir(parents=True)
            for name in (
                "plan.json",
                "receipt.json",
                "capture/mission.mcap",
                "capture/environment.json",
                "capture/nav2.yaml",
            ):
                (base / name).write_bytes(archive.read(f"{i}/{name}"))


def investigate(folder, rows):
    runtime = local_runtime(folder / "workbench.sqlite")
    count = 0
    with runtime.queue.owner(False):
        for i, row in enumerate(rows, 1):
            for clip in row["clips"]:
                if clip["status"] != "saved":
                    continue
                n = clip["index"] + 1
                path = folder / f"recording-{i:02d}" / f"episode-{n}" / "incident.json"
                case = runtime.bench.create(
                    path, f"EA-002 · 仿真 {i:02d} · 片段 {n} · {row['timeout_ms']} ms"
                )
                d = runtime.queue.detail(case.case_id)
                runtime.queue.admit(
                    "start", d.current_revision_id, d.case.version, f"edge-{i}-{n}", None
                )
                runtime.execute(runtime.queue.claim())
                rid = runtime.queue.detail(case.case_id).selected_run_id
                if not rid:
                    raise ValueError("Investigation did not complete")
                runtime.bench.verify(case.case_id)
                runtime.bench.report(case.case_id, rid, runtime.archive(None))
                count += 1
    return count


def run(workspaces, config, limits, folder, *, verify=False, workbench=False, shadow=None):
    if config.repeat_role != "observation" or not config.repeat_ms or not config.silence_ms:
        raise ValueError("Expected observation timing thresholds")
    if not 1 <= len(workspaces) <= 16:
        raise ValueError("Expected 1 to 16 campaigns")
    if verify:
        if workbench or folder.is_symlink() or folder.is_junction() or not folder.is_dir():
            raise ValueError("Verification requires an existing results folder and no --workbench")
    else:
        folder.mkdir(exist_ok=False, parents=True)
    rows = []
    seen = set()
    for workspace in workspaces:
        for recording, odometry in recordings_with_odometry(workspace):
            digest = recording[0]["recording_sha256"]
            if digest in seen:
                raise ValueError("Duplicate recording")
            seen.add(digest)
            target = folder / f"recording-{len(rows) + 1:02d}"
            if shadow is None:
                rows.append(trial(recording, config, limits, target, verify))
            else:
                session = shadow.begin()
                rows.append(
                    trial(
                        recording,
                        config,
                        limits,
                        target,
                        verify,
                        peer=odometry,
                        observe=session.offer,
                    )
                )
                # Only collect model outputs once the authoritative clips have been read back.
                shadow.complete(session, digest)
    if not rows or {p.name for p in folder.glob("recording-*")} != {
        f"recording-{i + 1:02d}" for i in range(len(rows))
    }:
        raise ValueError("Unexpected recording set")
    report = {
        "schema_version": "edge-retention-eval/v1",
        "scope": "offline_corridor_diff_drive",
        "clock": "simulation_ms",
        "signal": "/scan",
        "labels": "/bench/event",
        "topics": TOPICS,
        "config": config.model_dump(mode="json"),
        "limits": asdict(limits),
        "poll_ms": POLL_MS,
        "observer_sha256": sha256((ROOT / "edge/timing.py").read_bytes()).hexdigest(),
        "policy_sha256": sha256((ROOT / "edge/episodes.py").read_bytes()).hexdigest(),
        "summary": summarize(rows),
        "trials": rows,
    }
    if workbench:
        print(f"Verified workbench investigations: {investigate(folder, rows)}")
    artifact(folder / "index.html", render(report).encode(), verify)
    artifact(
        folder / "evaluation.json",
        (json.dumps(report, indent=2, sort_keys=True) + "\n").encode(),
        verify,
    )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspaces", nargs="*", type=Path)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--workbench", action="store_true")
    parser.add_argument("--config", type=Path, default=DEFAULT)
    parser.add_argument("--max-windows", type=int, default=Limits.max_windows)
    parser.add_argument("--max-duration-ms", type=int, default=Limits.max_duration_ms)
    parser.add_argument("--max-mcap-bytes", type=int, default=Limits.max_mcap_bytes)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path)
    mode.add_argument("--verify", type=Path)
    args = parser.parse_args()
    if args.demo == bool(args.workspaces) or (args.workbench and args.verify):
        parser.error("Choose --demo or campaign paths. --workbench requires --output.")
    with ExitStack() as stack:
        if args.demo:
            demo = Path(stack.enter_context(TemporaryDirectory()))
            unpack_demo(demo)
            args.workspaces = [demo]
        config = WindowConfig.model_validate_json(json.dumps(read(args.config)))
        limits = Limits(args.max_windows, args.max_duration_ms, args.max_mcap_bytes)
        result = run(
            args.workspaces,
            config,
            limits,
            args.output or args.verify,
            verify=bool(args.verify),
            workbench=args.workbench,
        )
        print(json.dumps(result["summary"], indent=2))


if __name__ == "__main__":
    main()

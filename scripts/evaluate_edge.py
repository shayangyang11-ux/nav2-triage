"""Read-only paired evaluation on verified NT-014 corridor captures."""

import argparse
import json
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from statistics import median

from edge.collector_guard import read
from evals.edge_timing import Label, replay, score
from evals.edge_view import render
from nav2_triage.adapters.experiments.navigation import LocalNavigation
from nav2_triage.application.experiments.campaign import Campaign
from nav2_triage.domain.retention import WindowConfig

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/collector/window-gap.json"
POLL_MS = 100


def recordings_with_odometry(workspace: Path):
    with (workspace / "campaign.json").open("rb") as stream:
        data = stream.read(262145)
    if len(data) > 262144:
        raise ValueError("Oversized campaign")
    job = Campaign.model_validate_json(data)
    if job.state != "completed":
        raise ValueError("Expected a completed campaign")
    runner = LocalNavigation(ROOT, workspace / "workbench.sqlite.navigation")
    for i, row in enumerate(job.rounds):
        trace = runner.verify(job, i)
        receipt = row.receipt
        if any("relay" in s.issues or "raw_scan" in s.issues for s in receipt.segments):
            raise ValueError("Injection does not match recording")
        start = receipt.segments[0].start_ms
        end = receipt.segments[-1].end_ms
        frames = [(t, stamp) for t, stamp, _ in trace.scan if start <= t < end]
        if not frames:
            raise ValueError("No observations")
        # Read the injection schedule and monitor response only on the scoring side.
        labels = []
        for s in receipt.segments:
            if s.phase not in ("freeze", "blackout"):
                continue
            stops = [
                t
                for t, action, reason in trace.states
                if s.start_ms <= t < s.end_ms and action == 1 and reason == "invalid source"
            ]
            labels.append(
                Label(
                    "header_repeated" if s.phase == "freeze" else "arrival_gap",
                    s.start_ms,
                    s.end_ms,
                    stops[0] if len(stops) == 1 else None,
                )
            )
        if len(labels) != 2:
            raise ValueError("Both independent events are required")
        identity = {
            "campaign_sha256": sha256(data).hexdigest(),
            "recording_sha256": receipt.recording_sha256,
            "params_sha256": receipt.params_sha256,
            "runner_sha256": job.plan.runner_sha256,
            "timeout_ms": job.thresholds()[i],
            "start_ms": start,
            "end_ms": end,
            "frames": len(frames),
        }
        odometry = [t for t, _ in trace.odom if start <= t < end]
        yield (identity, frames, labels, runner.recording_path(job, i)), odometry


def recordings(workspace: Path):
    for recording, _ in recordings_with_odometry(workspace):
        yield recording


def trials(workspace: Path, config: WindowConfig):
    for identity, frames, labels, _ in recordings(workspace):
        start, end = identity["start_ms"], identity["end_ms"]
        scores = {}
        for name, gap in (("repeat_only", None), ("combined", config.silence_ms)):
            alerts = replay(
                frames, start, end, repeat_ms=config.repeat_ms, silence_ms=gap, poll_ms=POLL_MS
            )
            scores[name] = asdict(
                score(labels, alerts, start, end, pre_ms=config.pre_ms, post_ms=config.post_ms)
            )
        yield {**identity, "scores": scores}


def summarize(rows, mode):
    runs = [row["scores"][mode] for row in rows]
    events = [e for run in runs for e in run["events"]]
    hits = [e for e in events if e["alert"]]
    delays = [e["delay_ms"] for e in hits]
    by_kind = {}
    for kind in ("header_repeated", "arrival_gap"):
        subset = [e for e in events if e["label"]["kind"] == kind]
        by_kind[kind] = {"events": len(subset), "hits": sum(bool(e["alert"]) for e in subset)}
    return {
        "events": len(events),
        "hits": len(hits),
        "misses": len(events) - len(hits),
        "false_alarms": sum(len(r["false_alarms"]) for r in runs),
        "median_delay_ms": median(delays) if delays else None,
        "by_kind": by_kind,
        "known_responses": sum(e["label"]["response_ms"] is not None for e in events),
        "responses_in_window": sum(e["response_in_window"] is True for e in hits),
        "onset_and_response": sum(e["onset_and_response"] is True for e in hits),
        "first_window_coverage": sum(e["in_first_window"] is True for e in events),
    }


def evaluate(workspaces, config):
    if config.repeat_role != "observation" or not config.silence_ms or not config.repeat_ms:
        raise ValueError("Expected observation role with repeat and silence thresholds")
    rows = [r for folder in workspaces for r in trials(folder, config)]
    if not rows or len({r["recording_sha256"] for r in rows}) != len(rows):
        raise ValueError("Expected distinct recordings")
    return {
        "schema_version": "edge-timing-eval/v1",
        "scope": "offline_independent_events",
        "profile": "corridor_diff_drive",
        "clock": "simulation_ms",
        "signal": "/scan",
        "labels": "/bench/event",
        "response": "/collision_monitor_state",
        "poll_ms": POLL_MS,
        "config": config.model_dump(mode="json"),
        "observer_sha256": sha256((ROOT / "edge/timing.py").read_bytes()).hexdigest(),
        "summary": {name: summarize(rows, name) for name in ("repeat_only", "combined")},
        "trials": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspaces", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=EXAMPLE)
    args = parser.parse_args()

    config = WindowConfig.model_validate_json(json.dumps(read(args.config)))
    report = evaluate(args.workspaces, config)
    page = render(report)
    args.output.mkdir(exist_ok=False, parents=True)
    (args.output / "evaluation.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf8"
    )
    (args.output / "index.html").write_text(page, encoding="utf8")
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()

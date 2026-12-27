"""Read-only campaign replay. Preview a provider-bound approval digest before any paid run."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

from nav2_triage.adapters.experiments.navigation import LocalNavigation
from nav2_triage.adapters.models.navigation import OfflinePlanner, RemotePlanner
from nav2_triage.application.experiments.campaign import Campaign
from nav2_triage.application.experiments.planner_evaluation import Comparison, evaluate
from nav2_triage.interfaces.navigation_report import render as render_round
from nav2_triage.interfaces.planner_comparison import render

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--output", type=Path, help="New directory, never overwritten")
    parser.add_argument("--providers", nargs="+", choices=("deepseek", "qwen"), default=[])
    parser.add_argument("--approve", help="Digest from a preview with the same providers")
    args = parser.parse_args()
    if len(set(args.providers)) != len(args.providers):
        parser.error("Duplicate provider")
    if args.approve and (not args.providers or not args.output):
        parser.error("Approval requires providers and an output directory")
    with (args.workspace / "campaign.json").open("rb") as handle:
        raw = handle.read(262145)
    if len(raw) > 262144:
        parser.error("Oversized campaign")
    job = Campaign.model_validate_json(raw)
    if job.state != "completed" or not job.finding:
        parser.error("Expected a completed campaign")
    runner = LocalNavigation(ROOT, args.workspace / "workbench.sqlite.navigation")
    pages = [
        render_round(r.receipt, runner.verify(job, i), job.thresholds()[i], local_links=False)
        for i, r in enumerate(job.rounds)
    ]

    digest = sha256(raw).hexdigest()
    remote = [RemotePlanner(name) for name in args.providers]
    approval = {
        "campaign_sha256": digest,
        "providers": [p.spec.model_dump() for p in remote],
        "scope": "navigation-replay/v1",
    }
    token = sha256(json.dumps(approval, sort_keys=True).encode()).hexdigest()
    if remote and not args.approve:
        print(json.dumps(approval, indent=2))
        print("Preview only. Numeric observations, action enums and local reference numbers.")
        print("No dispatch or retries. To authorize this run append --approve", token)
        return 0
    if args.approve and args.approve != token:
        parser.error("Approval mismatch. Preview again.")
    if not args.output:
        parser.error("Specify --output")
    out = args.output
    out.mkdir(parents=True, exist_ok=False)
    (out / "manifest.json").write_text(json.dumps(approval, indent=2) + "\n", encoding="utf8")
    for i, page in enumerate(pages, 1):
        (out / f"round-{i}.html").write_text(page, encoding="utf8")
    scores = []
    for planner in [OfflinePlanner(), *remote]:
        row = evaluate(job, planner)
        scores.append(row)
        (out / f"{row.spec.provider}.json").write_text(
            row.model_dump_json(indent=2) + "\n", encoding="utf8"
        )
        print(
            row.spec.model,
            row.outcome,
            [s.selection.choice if s.selection else s.issue for s in row.steps],
            row.elapsed_ms,
            row.input_tokens,
            row.output_tokens,
            row.estimated_microcny,
            flush=True,
        )
        report = Comparison(
            campaign_sha256=digest,
            recordings=tuple(r.receipt.recording_sha256 for r in job.rounds),
            recorded_ms=job.thresholds(),
            finding=job.finding,
            results=tuple(scores),
        )
        (out / "comparison.json").write_text(
            report.model_dump_json(indent=2) + "\n", encoding="utf8"
        )
        (out / "index.html").write_text(render(report), encoding="utf8")
    if any(row.outcome == "failed" for row in scores):
        return 1
    return 2 if any(row.outcome != "completed" for row in scores) else 0


if __name__ == "__main__":
    raise SystemExit(main())

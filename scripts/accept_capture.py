"""Rehearse an offline ZIP handoff and prove it cannot satisfy the site gate."""

import argparse
import json
from pathlib import Path

from nav2_triage.application.experiments.contracts import ExperimentRequest, TimingInput
from nav2_triage.application.experiments.feedback import analyze
from nav2_triage.application.experiments.navigation import propose
from nav2_triage.application.experiments.patterns import group_stale
from nav2_triage.application.experiments.prepare import prepare
from nav2_triage.application.experiments.review import check_environment
from nav2_triage.application.experiments.review import review as review_experiment
from nav2_triage.application.inspect import load_document
from nav2_triage.application.workbench.acceptance import SitePlan, Trial, assess_site
from nav2_triage.application.workbench.cases import ArchiveSource
from nav2_triage.bootstrap import local_runtime
from nav2_triage.domain.field import FieldContext
from nav2_triage.domain.incident import Window
from nav2_triage.interfaces.experiment_report import render_timing_controls, save_experiment
from nav2_triage.interfaces.report import save_report
from nav2_triage.interfaces.site_report import save_site

FIXTURE = Path(__file__).resolve().parents[1] / "examples/field"


def timing_controls(output, runner, engine):
    """Synthetic, independent of the case. Same grid and stale total for all four traces."""
    samples = (
        ([(100, 100), (120, 100), (140, 100), (160, 100)], {"repeated_header": 4}),
        ([(100, 100), (130, 105), (150, 125)], {"late_on_arrival": 4}),
        ([(100, 100)], {"arrival_gap": 4}),
        (
            [(100, 100), (120, 100), (160, 130)],
            {"repeated_header": 2, "arrival_gap": 1, "late_on_arrival": 1},
        ),
    )
    sections = []
    for pairs, expected in samples:
        data = TimingInput(
            window=Window(start_ns="100000000", end_ns="161000000"),
            timeout_ns="20000000",
            tick_ms=10,
            scans=tuple((str(log * 10**6), str(stamp * 10**6)) for log, stamp in pairs),
        )
        result = runner.execute(data, lambda: False, expected=engine)
        if not result or result.stale_ticks != 4 or result.first_stale_ns != "130000000":
            raise RuntimeError("Incorrect synthetic control")
        groups = group_stale(data, result)
        if {g.pattern: g.ticks for g in groups} != expected:
            raise RuntimeError("Incorrect pattern breakdown")
        sections.append((pairs, groups))
    (output / "timing-controls.html").write_text(render_timing_controls(sections), encoding="utf-8")


def experiment(output, runtime, trial):
    request = ExperimentRequest(
        schema_version="experiment-request/v1",
        template="scan_freshness/v1",
        case_id=trial.case_id,
        version=trial.version,
        run_id=trial.run_id,
    )
    jobs = runtime.experiments
    runner = jobs.runner
    environment = check_environment(runner)
    if not environment.verified:
        raise RuntimeError(f"Environment check failed: {environment.issue}")
    data = prepare(request, runtime.bench, runtime.archive(None), environment.engine)
    proposal = review_experiment(data)
    queued = jobs.submit("field-demo", data, expected_plan=proposal.plan_sha256)
    receipt = jobs.run(queued.experiment_id)
    result = receipt.result
    if (
        not result
        or (result.ticks, result.stale_ticks, result.arrival_gap_ticks, result.first_stale_ns)
        != (81, 49, 0, "1920000000")
        or jobs.submit("field-demo", data) != receipt
    ):
        raise RuntimeError("Timing experiment or idempotency check failed")
    (output / "experiment-request.json").write_text(
        request.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    (output / "experiment.json").write_text(
        receipt.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    save_experiment(output / "experiment.html", receipt, data.timing)
    comparison, profile, feedback = analyze(receipt, data.timing)
    if (
        feedback.assessment != "supported"
        or feedback.origin != "experiment_probe"
        or feedback.offset_ns != "395000000"
        or feedback.adjusted_age_ns != "85000000"
        or not feedback.anchor
        or feedback.anchor.observed_age_ns != "585000000"
    ):
        raise RuntimeError("Unexpected monitor hypothesis assessment")
    navigation = propose(feedback)
    if navigation is None:
        raise RuntimeError("Missing navigation proposal")
    (output / "navigation-plan.json").write_text(
        navigation.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    (output / "hypothesis-review.json").write_text(
        feedback.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    if (comparison.finding, comparison.removed_ticks, comparison.blackout.stale_ticks) != (
        "cleared",
        49,
        30,
    ):
        raise RuntimeError("Incorrect repeated timestamp comparison")
    (output / "repeat-control.json").write_text(
        comparison.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    (output / "timing-patterns.json").write_text(
        profile.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    timing_controls(output, runner, environment.engine)
    summary = review_experiment(data, receipt)
    if (
        summary.results["inspect_timing_result"].get("stale_ticks") != "49"
        or summary.results["inspect_repeat_control"].get("finding") != comparison.finding
        or summary.results["inspect_timing_patterns"].get("repeated_header") != "49"
        or summary.results["inspect_hypothesis_review"].get("assessment") != feedback.assessment
        or summary.plan_sha256 != proposal.plan_sha256
        or any(t.permission != "read_snapshot" for t in (*proposal.tools, *summary.tools))
    ):
        raise RuntimeError("Invalid experiment summary")
    for name, doc in (("environment", environment), ("proposal", proposal), ("brief", summary)):
        (output / f"experiment-{name}.json").write_text(
            doc.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
    return result.model_dump(mode="json"), environment.engine.sandbox.model_dump(mode="json")


def run(output: Path):
    output.mkdir(parents=True, exist_ok=False)
    runtime = local_runtime(output / "workbench.sqlite")
    bench, queue = runtime.bench, runtime.queue
    context = load_document(FIXTURE / "context.json", FieldContext)
    source = ArchiveSource(FIXTURE / "incident.zip", context=context)
    with queue.owner(False):
        preview = bench.preview(source)
        case = bench.create(source, "A03 · 导航停车复核", expected_bundle=preview.bundle_id)
        queue.admit("start", case.revisions[0].revision_id, 1, "field-demo", None)
        runtime.execute(queue.claim())
        current = queue.detail(case.case_id)
        rid = current.selected_run_id
        if not rid:
            raise RuntimeError("No completed investigation")
        report = bench.report(case.case_id, rid, runtime.archive(None))
        field = report.field_check
        if (
            not report.capture
            or report.capture.mode != "offline_replay"
            or report.capture.messages != 78
            or not field
            or field.comparison != "agrees"
            or field.onset_ns != "2100000000"
            or not field.evidence_id
            or not any(
                e.evidence_id == field.evidence_id
                and e.role == "odometry"
                and e.sample.log_ns == field.onset_ns
                for e in report.snapshot.evidence
            )
        ):
            raise RuntimeError("Unexpected motion or provenance")
        bench.export(case.case_id, 1, output / "export")
        if (
            output / "export/capture.zip"
        ).read_bytes() != source.path.read_bytes() or load_document(
            output / "export/context.json", FieldContext
        ) != context:
            raise RuntimeError("Export did not preserve the archive and context")
        save_report(output / "incident.html", report)
        trial = Trial(
            case_id=case.case_id,
            version=current.case.version,
            run_id=rid,
            scenario="unexpected_stop",
            expected_reason="invalid_source_with_stale_scan",
            expected_boundary="smoothed_to_output",
        )
        plan = SitePlan(
            schema_version="site-plan/v1",
            device_id="amr-01",
            software_version="synthetic-v1",
            target_sha256=report.snapshot.deployment.config_id.removeprefix("target-"),
            trials=(trial,),
        )
        (output / "site-plan.json").write_text(
            plan.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        review = assess_site(plan, bench, runtime.archive(None))
        row = review.results[0]
        if (
            review.status != "blocked"
            or review.eligible
            or len(review.missing) != 3
            or set(row.blockers) != {"offline_replay", "synthetic_reference", "review_not_closed"}
            or row.verdict != "mechanism_supported"
            or row.archive_sha256 != context.archive_sha256
        ):
            raise RuntimeError("Synthetic review did not produce the expected blockers")
        (output / "site-review.json").write_text(
            review.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        save_site(output / "site-review.html", review)
        timing, sandbox = experiment(output, runtime, trial)
        return {
            "messages": report.capture.messages,
            "onset_ns": field.onset_ns,
            "reason": row.reason,
            "boundary": row.boundary,
            "site_status": review.status,
            "eligible": review.eligible,
            "blockers": row.blockers,
            "archive_sha256": row.archive_sha256,
            "timing": timing,
            "sandbox": sandbox,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().output)))

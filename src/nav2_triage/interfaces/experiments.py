"""Operator CLI. Execution needs only the private ledger, never a live workbench."""

import json
from collections.abc import Callable
from importlib.metadata import version as build_version
from pathlib import Path
from typing import Annotated

import typer

from nav2_triage.application.experiments.comparison import compare as compare_timing
from nav2_triage.application.experiments.contracts import Experiment, ExperimentRequest, Frozen
from nav2_triage.application.experiments.feedback import analyze
from nav2_triage.application.experiments.patterns import patterns as timing_patterns
from nav2_triage.application.experiments.prepare import prepare
from nav2_triage.application.experiments.regression import regress as run_suite
from nav2_triage.application.experiments.review import ExperimentReview, check_environment, review
from nav2_triage.application.experiments.runtime import ExperimentHost
from nav2_triage.application.experiments.suite import RegressionReport, TimingReference, TimingSuite
from nav2_triage.application.history import Archive
from nav2_triage.application.inspect import load_document
from nav2_triage.application.ports import InputError, RecordingReader
from nav2_triage.application.workbench.cases import Workbench
from nav2_triage.interfaces.experiment_report import save_experiment
from nav2_triage.interfaces.regression_report import export as save_regression
from nav2_triage.interfaces.simulation import register as simulation_commands

LedgerPath = Annotated[
    Path, typer.Option("--ledger", help="Dedicated local experiment SQLite file.")
]
Json = Annotated[bool, typer.Option("--json")]
ExpectedPlan = Annotated[str | None, typer.Option("--expect-plan", help="Approved plan SHA256.")]
ExpectedSequence = Annotated[
    int | None, typer.Option("--expect-sequence", min=1, help="Observed event count from status.")
]


def show(job: Experiment, as_json: bool) -> int:
    if as_json:
        typer.echo(job.model_dump_json())
    else:
        typer.echo(
            f"{job.experiment_id} | {job.status} | {job.plan.request.template} | attempts {job.attempts}"
        )
        typer.echo(f"Plan SHA256: {job.plan_sha256}")
        typer.echo(f"Event sequence: {len(job.events)}")
        if issue := job.events[-1].issue:
            typer.echo(f"Issue: {issue}")
        if result := job.result:
            typer.echo(
                f"Timing model only | stale ticks {result.stale_ticks}/{result.ticks} | first stale (ns) {result.first_stale_ns or '-'} | max age (ns) {result.max_age_ns}"
            )
            typer.echo(
                f"Of stale ticks: recent arrival {result.recent_arrival_stale_ticks} | arrival gap {result.arrival_gap_ticks}"
            )
    return {"failed": 3, "timed_out": 3, "interrupted": 1, "cancelled": 1, "cancelling": 1}.get(
        job.status, 0
    )


def _summary(view: ExperimentReview, as_json: bool) -> None:
    if as_json:
        typer.echo(view.model_dump_json())
        return
    typer.echo(f"{view.stage} | plan SHA256 {view.plan_sha256}")
    for tool, result in view.results.items():
        typer.echo(tool + " | " + " ".join(f"{v.name}={v.value}" for v in result.facts))


def commands(
    factory: ExperimentHost,
    reader: RecordingReader,
    workspace: Callable[[Path], Workbench],
    archive: Callable[[Path], Archive],
) -> typer.Typer:
    app = typer.Typer(help="Freeze and run bounded offline experiments.", no_args_is_help=True)

    simulation_commands(app, reader)

    @app.command()
    def regress(
        suite: Path,
        output: Annotated[Path, typer.Option("--output", "-o")],
        baseline: Annotated[Path | None, typer.Option("--baseline")] = None,
        prior: Annotated[
            Path | None, typer.Option("--prior", help="Verify a prior report and rerun all cases.")
        ] = None,
        record: Annotated[
            bool, typer.Option("--record", help="Create a new reference for review.")
        ] = False,
        as_json: Json = False,
    ) -> int:
        """Rerun a bounded scan suite against an explicit reference or record one."""
        if record and prior:
            raise InputError("invalid_mode", "Reproduction requires --baseline")
        if (baseline is None) != record:
            raise InputError("invalid_mode", "Choose exactly one of --baseline and --record")
        cases = load_document(suite, TimingSuite)
        reference = load_document(baseline, TimingReference) if baseline else None
        if output.exists():
            raise InputError("output_exists", "Choose a new report directory")
        report = run_suite(
            cases,
            reference,
            factory.runner,
            build_version("nav2-triage"),
            prior=load_document(prior, RegressionReport) if prior else None,
        )
        output.mkdir(parents=True, exist_ok=False)
        save_regression(report, output)
        if as_json:
            typer.echo(report.model_dump_json())
        else:
            typer.echo(
                f"Timing model only | {report.reference_version or 'record'} -> {report.version} | {report.status}"
            )
            if repro := report.reproduction:
                typer.echo(
                    f"Rerun of {repro.prior_version} | {repro.prior_sha256} | same engine {repro.same_environment}"
                )
            for row in report.cases:
                typer.echo(
                    f"{row.name} | {row.status} | {row.reason} {' '.join(row.changed)}".strip()
                )
            typer.echo(str(output / "index.html"))
        return report.exit_code

    @app.command()
    def environment(as_json: Json = False) -> int:
        """Verify native guard setup with a synthetic worker and no ledger."""
        check = check_environment(factory.runner)
        if as_json:
            typer.echo(check.model_dump_json())
        else:
            typer.echo("Environment: " + ("verified" if check.verified else str(check.issue)))
            typer.echo(check.engine.model_dump_json(indent=2))
        return 0 if check.verified else 3

    def freeze(request: Path, db: Path) -> Frozen:
        return prepare(
            load_document(request, ExperimentRequest),
            workspace(db),
            archive(db),
            factory.runner.engine(),
        )

    @app.command()
    def preview(
        request: Path, db: Annotated[Path, typer.Option("--db")], as_json: Json = False
    ) -> None:
        """Inspect a bounded proposal without queuing or executing it."""
        _summary(review(freeze(request, db)), as_json)

    @app.command()
    def brief(experiment_id: str, ledger: LedgerPath, as_json: Json = False) -> None:
        """Return scope-bound Agent tool results without disclosing raw observations."""
        job, data = factory(ledger).ledger.read(experiment_id)
        _summary(review(data, job), as_json)

    @app.command()
    def compare(experiment_id: str, ledger: LedgerPath, as_json: Json = False) -> None:
        """Compare repeated headers against three controls without re-dispatch."""
        job, data = factory(ledger).ledger.read(experiment_id)
        comparison = compare_timing(job, data.timing)
        if as_json:
            typer.echo(comparison.model_dump_json())
            return
        typer.echo(f"Timing model only | {comparison.finding} | {comparison.baseline.ticks} ticks")
        for name in ("baseline", "candidate", "normal", "blackout"):
            row = getattr(comparison, name)
            typer.echo(f"{name}: {row.stale_ticks} stale, {row.arrival_gap_ticks} arrival gaps")
        typer.echo(f"Plan SHA256: {comparison.plan_sha256}")

    @app.command()
    def patterns(experiment_id: str, ledger: LedgerPath, as_json: Json = False) -> None:
        """Partition stale ticks by observable timing patterns, without dispatch."""
        job, data = factory(ledger).ledger.read(experiment_id)
        profile = timing_patterns(job, data.timing)
        if as_json:
            typer.echo(profile.model_dump_json())
            return
        typer.echo(f"Timing model only | stale ticks {profile.stale_ticks}/{profile.ticks}")
        for row in profile.groups:
            typer.echo(
                f"{row.pattern}: {row.ticks} ticks, {row.runs} runs, first +{row.first.offset_ns} ns"
            )
        typer.echo(f"Plan SHA256: {profile.plan_sha256}")

    @app.command()
    def feedback(experiment_id: str, ledger: LedgerPath, as_json: Json = False) -> None:
        """Reassess the timing hypothesis at the pinned monitor event without dispatch."""
        job, data = factory(ledger).ledger.read(experiment_id)
        result = analyze(job, data.timing).feedback
        if as_json:
            typer.echo(result.model_dump_json())
            return
        typer.echo(f"{result.hypothesis} | {result.assessment} | {result.reason}")
        typer.echo(f"Timing model only | {result.next_check} | {result.stop}")
        typer.echo(f"Plan SHA256: {result.plan_sha256}")

    @app.command()
    def pending(ledger: LedgerPath, as_json: Json = False) -> None:
        """Find unfinished experiments after a restart."""
        jobs = factory(ledger).ledger.pending()
        if as_json:
            typer.echo(json.dumps({"experiments": [j.model_dump(mode="json") for j in jobs]}))
        else:
            for job in jobs:
                show(job, False)

    @app.command()
    def submit(
        request: Path,
        db: Annotated[Path, typer.Option("--db")],
        ledger: LedgerPath,
        key: Annotated[str, typer.Option("--key")],
        expected_plan: ExpectedPlan = None,
        as_json: Json = False,
    ) -> int:
        """Verify the selected case and queue an immutable experiment."""
        if db.resolve() == ledger.resolve():
            raise InputError("invalid_database", "Use separate case and experiment databases")
        runtime = factory(ledger)
        data = freeze(request, db)
        return show(runtime.submit(key, data, expected_plan=expected_plan), as_json)

    @app.command()
    def run(
        experiment_id: str,
        ledger: LedgerPath,
        as_json: Json = False,
        resume: Annotated[bool, typer.Option("--resume")] = False,
        expected_plan: ExpectedPlan = None,
        expected_sequence: ExpectedSequence = None,
    ) -> int:
        """Dispatch a queued experiment or explicitly retry an interrupted one."""
        job = factory(ledger).act(
            experiment_id,
            "resume" if resume else "run",
            sequence=expected_sequence,
            digest=expected_plan,
        )
        return show(job, as_json)

    @app.command()
    def status(experiment_id: str, ledger: LedgerPath, as_json: Json = False) -> int:
        """Read the latest receipt and transition history."""
        return show(factory(ledger).status(experiment_id), as_json)

    @app.command()
    def report(
        experiment_id: str,
        ledger: LedgerPath,
        output: Annotated[Path, typer.Option("--output", "-o")],
        as_json: Json = False,
    ) -> int:
        """Export the verified result and timing plot to a new offline HTML file."""
        job, data = factory(ledger).ledger.read(experiment_id)
        save_experiment(output, job, data.timing)
        return show(job, as_json)

    @app.command()
    def cancel(
        experiment_id: str,
        ledger: LedgerPath,
        as_json: Json = False,
        expected_plan: ExpectedPlan = None,
        expected_sequence: ExpectedSequence = None,
    ) -> int:
        """Request cancellation, retaining any prior terminal result."""
        job = factory(ledger).act(
            experiment_id, "cancel", sequence=expected_sequence, digest=expected_plan
        )
        return show(job, as_json)

    @app.command()
    def recover(
        experiment_id: str,
        ledger: LedgerPath,
        as_json: Json = False,
        expected_plan: ExpectedPlan = None,
        expected_sequence: ExpectedSequence = None,
    ) -> int:
        """Reconcile a lost owner without dispatching any work."""
        job = factory(ledger).act(
            experiment_id, "recover", sequence=expected_sequence, digest=expected_plan
        )
        return show(job, as_json)

    return app

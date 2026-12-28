"""Run, replay and report investigations against a bound recording."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer

from nav2_triage.application.history import Archive
from nav2_triage.application.investigate import Investigation, Investigator, Limits
from nav2_triage.application.ports import (
    InputError,
)
from nav2_triage.application.report import Report, build_report
from nav2_triage.interfaces.commands import Database, JsonOption
from nav2_triage.interfaces.report import save_report


def emit(result: Investigation, as_json: bool) -> int:
    trace = result.trace
    if as_json:
        typer.echo(result.model_dump_json())
    else:
        typer.echo(f"{result.incident_id} | {trace.model_id} | {trace.status} ({trace.reason})")
        typer.echo(f"run_id={trace.run_id}")
        for receipt in trace.receipts:
            facts = " ".join(f"{f.name}={f.value}" for f in receipt.result.facts)
            typer.echo(
                f"{receipt.call_id.split(':')[1]}. {receipt.tool} [{receipt.result.status}] {facts}"
            )
        if result.decision:
            decision = result.decision
            typer.echo(f"Verified: {decision.verdict} | {decision.reason}")
            for label, values in (
                ("Limits", decision.limitations),
                ("Next", decision.next_steps),
            ):
                if values:
                    typer.echo(f"{label}: {', '.join(values)}")
        metrics = trace.metrics
        typer.echo(
            f"{metrics.steps} steps | {metrics.executions} executions | {metrics.elapsed_ms} ms"
        )
    return {"completed": 0, "failed": 3, "cancelled": 130}[trace.status]


def register(
    app: typer.Typer, investigator: Investigator | None, archive: Callable[[Path], Archive]
) -> None:
    def resolve_report(manifest: Path, db: Path | None, run_id: str | None) -> Report:
        if investigator is None:
            raise RuntimeError("Investigator is not configured")
        if (db is None) != (run_id is None):
            raise InputError("usage", "Supply --db and --run-id together")
        prior = archive(db).replay(run_id) if db is not None and run_id is not None else None
        return build_report(manifest, investigator, archived=prior)

    @app.command("capture-plan")
    def capture_plan_command(
        manifest: Path,
        as_json: JsonOption = False,
        db: Annotated[Path | None, typer.Option("--db")] = None,
        run_id: Annotated[str | None, typer.Option("--run-id")] = None,
    ) -> int:
        """Export a verified evidence request. Never dispatch a capture or device command."""
        report = resolve_report(manifest, db, run_id)
        plan = report.capture_plan
        if as_json:
            typer.echo(plan.model_dump_json() if plan else "null")
        elif plan:
            typer.echo(
                f"{plan.incident_id} | {plan.purpose} | [{plan.window.start_ns}, {plan.window.end_ns}) ns"
            )
            typer.echo(plan.instruction)
            for stream in plan.streams:
                typer.echo(f"{stream.role} | {stream.topic or '-'} | {stream.origin}")
        else:
            typer.echo("No verified capture plan available")
        return 0 if plan else 1

    @app.command("report")
    def report_command(
        manifest: Path,
        output: Annotated[
            Path | None, typer.Option("--output", "-o", help="New offline .html file.")
        ] = None,
        db: Annotated[Path | None, typer.Option("--db")] = None,
        run_id: Annotated[str | None, typer.Option("--run-id")] = None,
        as_json: JsonOption = False,
    ) -> None:
        """Review a fresh investigation or join a saved run to the original recording."""
        if output is None and not as_json:
            raise InputError("usage", "Specify --output FILE.html or --json")
        report = resolve_report(manifest, db, run_id)
        if output is not None:
            save_report(output, report)
        if as_json:
            typer.echo(report.model_dump_json())
        else:
            typer.echo(
                f"{report.snapshot.incident_id} | {len(report.snapshot.evidence)} records | {output}"
            )

    @app.command("history")
    def history_command(
        db: Database,
        as_json: JsonOption = False,
        limit: Annotated[int, typer.Option(min=1, max=500)] = 50,
    ) -> None:
        """List recent runs, including open checkpoints after interruption."""
        log = archive(db).store.history(limit)
        if as_json:
            typer.echo(log.model_dump_json())
        else:
            typer.echo(
                "RUN ID                            STATUS      SEQ  UPDATED (UTC)             INCIDENT"
            )
            for row in log.runs:
                typer.echo(
                    f"{row.run_id}  {row.status:10} {row.seq:4}  {row.updated_utc}  {row.incident_id}"
                )

    @app.command("resume")
    def resume_command(
        manifest: Path,
        run_id: Annotated[str, typer.Option("--run-id")],
        db: Database,
        as_json: JsonOption = False,
    ) -> int:
        """Resume an open run against its original input, permissions and limits."""
        return emit(archive(db).execute(manifest, resume=run_id), as_json)

    @app.command("cancel")
    def cancel_command(run_id: str, db: Database, as_json: JsonOption = False) -> None:
        """Atomically cancel an open run. Existing terminal outcomes remain unchanged."""
        result = archive(db).store.cancel(run_id).result
        if result is None:
            raise RuntimeError("Missing terminal state")
        emit(result, as_json)

    @app.command("replay")
    def replay_command(
        run_id: str,
        db: Database,
        as_json: JsonOption = False,
        policy: Annotated[
            bool,
            typer.Option(
                "--policy", help="Check each offline policy choice against recorded results."
            ),
        ] = False,
    ) -> None:
        """Read and validate a closed investigation without opening the recording."""
        result = archive(db).replay(run_id, policy=policy)
        emit(result, as_json)
        if policy and not as_json:
            typer.echo("Recorded policy choices match.")

    @app.command("investigate")
    def investigate_command(
        manifest: Path,
        as_json: JsonOption = False,
        max_steps: Annotated[int, typer.Option(min=1, max=8)] = 8,
        max_tools: Annotated[int, typer.Option(min=0, max=6)] = 6,
        max_tokens: Annotated[
            int, typer.Option(min=1, max=60000, help="Offline accounting uses UTF-8 bytes.")
        ] = 60000,
        timeout_ms: Annotated[int, typer.Option(min=1, max=120000)] = 120000,
        db: Annotated[
            Path | None, typer.Option("--db", help="Keep durable checkpoints in this SQLite file.")
        ] = None,
    ) -> int:
        """Run the offline scripted investigator. No provider or robot connection."""
        if investigator is None:
            raise RuntimeError("Investigator is not configured")
        limits = Limits(steps=max_steps, tools=max_tools, tokens=max_tokens, wall_ms=timeout_ms)
        result = (
            investigator.investigate(manifest, limits=limits)
            if db is None
            else archive(db).execute(manifest, limits=limits)
        )
        return emit(result, as_json)

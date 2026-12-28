"""Inspect offline runtime accounting and audit tools."""

from pathlib import Path
from typing import Annotated

import typer

from nav2_triage.application.comparison import read_report
from nav2_triage.application.ports import (
    InputError,
    RecordingReader,
)
from nav2_triage.application.preflight import preflight
from nav2_triage.application.tool_audit import audit_tools
from nav2_triage.interfaces.commands import JsonOption


def register(app: typer.Typer, reader: RecordingReader) -> None:
    @app.command("runtime")
    def runtime_command(report_json: Path, as_json: JsonOption = False) -> int:
        """Review per-step charges and timing from a local report without model calls."""
        data = read_report(report_json).runtime
        if not data:
            raise InputError("legacy_report", "No runtime ledger in this report")
        if as_json:
            typer.echo(data.model_dump_json())
        else:
            typer.echo(f"{data.run_id} | {data.outcome} | {data.accounting} | {data.elapsed_ms} ms")
            for row in data.steps:
                typer.echo(
                    f"{row.step} | {row.selected or '-'} | {row.outcome} | model_us={row.model_us} | tool_us={row.tool_us} | microcny={row.cost_microcny}"
                )
        return 0

    @app.command("audit-tools")
    def audit_tools_command(
        manifest: Path,
        workers: Annotated[int, typer.Option(min=1, max=2)] = 1,
        as_json: JsonOption = False,
    ) -> int:
        """Measure read-only tools and separate alternative branches. No model or verdict."""
        audit = audit_tools(preflight(manifest, reader), workers=2 if workers == 2 else 1)
        if as_json:
            typer.echo(audit.model_dump_json())
        else:
            typer.echo(
                f"{audit.status} | {audit.reason} | executions={audit.executions} | elapsed_us={audit.elapsed_us}"
            )
            for row in audit.rows:
                typer.echo(
                    f"{row.tool} | {'alternative' if row.alternative else 'prefix'} | {row.duration_us} us"
                )
        return 0 if audit.status == "completed" else 3

"""Preview disclosure and explicitly authorize a provider run."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer

from nav2_triage.application.cloud import CloudGateway
from nav2_triage.application.comparison import compare
from nav2_triage.application.ports import (
    InputError,
    RecordingReader,
)
from nav2_triage.application.preflight import preflight
from nav2_triage.application.report import cloud_report
from nav2_triage.interfaces.commands import JsonOption
from nav2_triage.interfaces.commands.investigations import emit
from nav2_triage.interfaces.report import save_report


def register(
    app: typer.Typer, reader: RecordingReader, cloud_factory: Callable[[str], CloudGateway] | None
) -> None:
    @app.command("compare-cloud")
    def compare_command(left: Path, right: Path, as_json: JsonOption = False) -> None:
        """Compare two exported JSON reports offline, retaining failed runs."""
        pair = compare(left, right)
        if as_json:
            typer.echo(pair.model_dump_json())
            return
        for row in pair.runs:
            typer.echo(
                f"{row.provider} | {row.requested_model} | {row.status} ({row.reason}) | "
                f"{row.verdict or '-'} | {row.elapsed_ms} ms | tokens {row.input_tokens}/{row.output_tokens} | "
                f"known estimate CNY {row.known_estimate_microcny / 1_000_000:.6f} | usage_known={row.usage_known}"
            )
        typer.echo(
            f"Same verified decision: {pair.same_decision if pair.same_decision is not None else 'unavailable'}"
        )

    @app.command("cloud")
    def cloud_command(
        manifest: Path,
        provider: Annotated[str, typer.Option("--provider", help="deepseek or qwen (Beijing).")],
        approve: Annotated[
            str | None, typer.Option("--approve", help="Approval digest from an offline preview.")
        ] = None,
        budget: Annotated[int, typer.Option("--budget-microcny", min=1, max=200000)] = 200000,
        output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
        as_json: JsonOption = False,
    ) -> int:
        """Preview disclosure offline. Only a matching --approve starts a paid run."""
        if cloud_factory is None:
            raise InputError("cloud_unavailable", "No cloud integration configured")
        gateway = cloud_factory(provider)
        snapshot = preflight(manifest, reader)
        if approve is None:
            plan = gateway.preview(snapshot, budget)
            if as_json:
                typer.echo(plan.model_dump_json())
            else:
                typer.echo("OFFLINE PREVIEW | no provider calls | review before sending")
                typer.echo(plan.disclosure.model_dump_json(indent=2))
                typer.echo(f"To authorize this run, append --approve {plan.approval}")
            return 0
        if output is not None:
            if (
                output.exists()
                or output.is_symlink()
                or output.suffix.lower() != ".html"
                or not output.parent.is_dir()
            ):
                raise InputError(
                    "invalid_output", "Choose a new .html file in an existing directory"
                )
        result, audit = gateway.execute(snapshot, reader, budget, approve)
        report = cloud_report(snapshot, result, audit)
        if as_json:
            typer.echo(report.model_dump_json())
        else:
            emit(result, False)
            metrics = result.trace.metrics
            u = metrics.usage
            typer.echo(
                f"{provider} | {gateway.profile.model} | tokens in={u.input_tokens} out={u.output_tokens} "
                f"| estimated CNY {u.cost_microcny / 1_000_000:.6f} (known responses, list rates) | usage_known={metrics.usage_known}"
            )
            if report.rule_fallback:
                typer.echo(
                    f"Local rules only: {report.rule_fallback.verdict} | {report.rule_fallback.reason}"
                )
        if output is not None:
            try:
                save_report(output, report)
            except (OSError, InputError):
                typer.echo(
                    "HTML save failed after execution. Do not resend automatically.", err=True
                )
                return 3
        return {"completed": 0, "failed": 3, "cancelled": 130}[result.trace.status]

"""Local operator commands. JSON output never discloses workspace paths."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer

from nav2_triage.application.history import Archive
from nav2_triage.application.inspect import load_document
from nav2_triage.application.ports import InputError
from nav2_triage.application.workbench.acceptance import SitePlan, assess_site
from nav2_triage.application.workbench.cases import ArchiveSource, Source, Workbench
from nav2_triage.application.workbench.contracts import (
    Case,
    FieldContext,
    Handoff,
    Migration,
    Relation,
)
from nav2_triage.interfaces.report import save_report
from nav2_triage.interfaces.site_report import save_site

Database = Annotated[Path, typer.Option("--db", help="Local workbench database.")]
Json = Annotated[bool, typer.Option("--json")]
Version = Annotated[int, typer.Option("--version", min=1, help="Expected case version.")]
Ordinal = Annotated[int, typer.Option("--revision", min=1, help="Material revision number.")]


def _source(path: Path, target: Path | None, digest: str | None, context: Path | None) -> Source:
    if path.suffix.lower() == ".zip":
        return ArchiveSource(
            path, target, digest, load_document(context, FieldContext) if context else None
        )
    if target or digest or context:
        raise InputError("mixed_import", "Context, target and archive digest require a ZIP")
    return path


def _show(case: Case, as_json: bool) -> None:
    if as_json:
        typer.echo(case.model_dump_json())
        return
    typer.echo(f"{case.case_id} | version={case.version} | {case.title}")
    for row in case.revisions:
        data = row.material
        typer.echo(
            f"V{row.ordinal} {row.relation} | {data.incident_id} | {data.device_id or '-'} | {data.coverage} | {row.reason}"
        )
        typer.echo(f"  revision_id={row.revision_id} input={data.input_sha256}")
        if c := data.capture:
            typer.echo(
                f"  {c.mode} | {c.origin} | {c.state} | {c.messages} messages | ZIP SHA256 {c.archive_sha256}"
            )
            for finding in c.findings:
                typer.echo(f"  Review: {finding}")
        if row.source_run_id:
            typer.echo(f"  source_run_id={row.source_run_id}")
        for link in row.runs:
            typer.echo(f"  run_id={link.run_id}")


def commands(
    workspace: Callable[[Path], Workbench],
    migrate: Callable[[Path, Path], Migration],
    archive: Callable[[Path], Archive],
) -> typer.Typer:
    app = typer.Typer(
        no_args_is_help=True, help="Manage local cases and immutable recording revisions."
    )

    @app.command("create")
    def create(
        manifest: Path,
        db: Database,
        title: Annotated[str, typer.Option("--title")],
        target: Path | None = None,
        sha256: str | None = None,
        context: Path | None = None,
        run_id: str | None = None,
        as_json: Json = False,
    ) -> None:
        """Create a case from an incident manifest or collector evidence ZIP."""
        _show(
            workspace(db).create(_source(manifest, target, sha256, context), title, run_id=run_id),
            as_json,
        )

    @app.command("append")
    def append(
        case_id: str,
        manifest: Path,
        db: Database,
        version: Version,
        relation: Annotated[Relation, typer.Option("--relation")],
        reason: Annotated[str, typer.Option("--reason")],
        target: Path | None = None,
        sha256: str | None = None,
        context: Path | None = None,
        handoff: Path | None = None,
        source_run_id: str | None = None,
        run_id: str | None = None,
        as_json: Json = False,
    ) -> None:
        """Append a supplement, correction or reproduction with an operator reason."""
        _show(
            workspace(db).append(
                case_id,
                version,
                _source(manifest, target, sha256, context),
                handoff=load_document(handoff, Handoff) if handoff else None,
                relation=relation,
                reason=reason,
                source_run_id=source_run_id,
                run_id=run_id,
            ),
            as_json,
        )

    @app.command("link")
    def link(
        case_id: str,
        run_id: str,
        db: Database,
        version: Version,
        revision: Ordinal,
        as_json: Json = False,
    ) -> None:
        """Link a matching historical run to one revision."""
        _show(workspace(db).link(case_id, version, revision, run_id), as_json)

    @app.command("show")
    def show(case_id: str, db: Database, as_json: Json = False) -> None:
        """Read recorded metadata without scanning large files."""
        _show(workspace(db).repository.get(case_id), as_json)

    @app.command("list")
    def recent(
        db: Database,
        limit: Annotated[int, typer.Option(min=1, max=500)] = 50,
        as_json: Json = False,
    ) -> None:
        """List recently updated cases."""
        result = workspace(db).repository.recent(limit)
        if as_json:
            typer.echo(result.model_dump_json())
        else:
            for row in result.cases:
                typer.echo(
                    f"{row.case_id} | version={row.version} | revisions={row.revisions} | {row.updated_utc} | {row.title}"
                )

    @app.command("verify")
    def verify(case_id: str, db: Database, as_json: Json = False) -> None:
        """Verify all managed files, preflight fingerprints and historical links."""
        _show(workspace(db).verify(case_id), as_json)
        if not as_json:
            typer.echo("All revisions verified")

    @app.command("export")
    def export(
        case_id: str,
        db: Database,
        revision: Ordinal,
        output: Annotated[Path, typer.Option("--output", "-o")],
        as_json: Json = False,
    ) -> None:
        """Copy one verified bundle to a new directory."""
        row = workspace(db).export(case_id, revision, output)
        typer.echo(row.model_dump_json() if as_json else str(output / "manifest.json"))

    @app.command("report")
    def report(
        case_id: str,
        run_id: str,
        db: Database,
        output: Annotated[Path, typer.Option("--output", "-o")],
        as_json: Json = False,
    ) -> None:
        """Build an offline report from a linked run and its managed files."""
        result = workspace(db).report(case_id, run_id, archive(db))
        save_report(output, result)
        typer.echo(result.model_dump_json() if as_json else str(output))

    @app.command("acceptance")
    def acceptance(
        plan: Path,
        db: Database,
        output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
        as_json: Json = False,
    ) -> int:
        """Replay a site plan. Exit 1 when evidence is missing or blocked."""
        result = assess_site(load_document(plan, SitePlan), workspace(db), archive(db))
        if output:
            save_site(output, result)
        if as_json:
            typer.echo(result.model_dump_json())
        else:
            typer.echo(f"{result.status} | {result.eligible}/{len(result.results)} eligible")
            for issue in result.blockers:
                typer.echo(issue)
            for missing in result.missing:
                typer.echo(f"Missing: {missing}")
            for row in result.results:
                typer.echo(
                    f"{row.trial.case_id} | {row.trial.scenario} | {', '.join(row.blockers) or 'eligible'}"
                )
        return int(result.status == "blocked")

    @app.command("migrate")
    def upgrade(source: Path, db: Database, as_json: Json = False) -> None:
        """Copy a legacy run database to a new workbench without changing the source."""
        result = migrate(source, db)
        typer.echo(
            result.model_dump_json() if as_json else f"Copied {result.runs} runs to a v2 workspace"
        )

    return app

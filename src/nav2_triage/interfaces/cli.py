"""CLI boundary: a single JSON document on stdout in machine mode."""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Annotated

import typer
from typer.exceptions import TyperException

from nav2_triage.application.bundles import Bundles
from nav2_triage.application.cloud import CloudGateway
from nav2_triage.application.experiments.runtime import ExperimentHost
from nav2_triage.application.history import Archive, StoreError
from nav2_triage.application.inspect import inspect_incident
from nav2_triage.application.investigate import Investigator
from nav2_triage.application.launch_trace import LaunchReader
from nav2_triage.application.motion_review import MotionReader
from nav2_triage.application.ports import (
    Failure,
    InputError,
    RecordingReader,
)
from nav2_triage.application.project_diff import ProjectReader
from nav2_triage.application.recovery import RecoverFile
from nav2_triage.application.repair_patch import PatchStore
from nav2_triage.application.repair_plan import PlanningModel
from nav2_triage.application.workbench.cases import Workbench
from nav2_triage.application.workbench.contracts import Migration
from nav2_triage.interfaces.cases import commands
from nav2_triage.interfaces.commands import (
    Database,
    JsonOption,
    captures,
    cloud,
    devices,
    diagnostics,
    intake,
    investigations,
    motion_review,
    runtime,
)
from nav2_triage.interfaces.experiments import commands as experiment_commands
from nav2_triage.interfaces.launch_trace import register_launch_trace
from nav2_triage.interfaces.project_diff import register_project_diff
from nav2_triage.interfaces.repair_patch import register_patch_review


def execute(
    args: Sequence[str],
    reader: RecordingReader,
    investigator: Investigator | None = None,
    archive_factory: Callable[[Path], Archive] | None = None,
    cloud_factory: Callable[[str], CloudGateway] | None = None,
    workspace_factory: Callable[[Path], Workbench] | None = None,
    migrate: Callable[[Path, Path], Migration] | None = None,
    server: Callable[[Path, int, bool], None] | None = None,
    recover: RecoverFile | None = None,
    bundles: Bundles | None = None,
    experiments: ExperimentHost | None = None,
    project: ProjectReader | None = None,
    launch: LaunchReader | None = None,
    source_planner: PlanningModel | None = None,
    patch_store: PatchStore | None = None,
    motion_reader: MotionReader | None = None,
) -> int:
    app = typer.Typer(add_completion=False, no_args_is_help=True)
    if project:
        register_project_diff(app, reader, project)
        if patch_store:
            register_patch_review(app, project, patch_store)
        if launch:
            register_launch_trace(app, reader, project, launch, source_planner, patch_store)

    @app.callback()
    def root() -> None:
        """Inspect local Nav2 incident recordings."""

    @app.command("serve")
    def serve_command(
        db: Database,
        port: Annotated[int, typer.Option(min=1024, max=65535)] = 8765,
        upgrade: Annotated[
            bool,
            typer.Option("--upgrade", help="Back up and migrate a local v2 or v3 case database."),
        ] = False,
    ) -> None:
        """Open or create a local workbench on 127.0.0.1 only."""
        if server is None:
            raise RuntimeError("Local service is not configured")
        server(db, port, upgrade)

    @app.command("inspect")
    def inspect_command(
        manifest: Path,
        as_json: JsonOption = False,
    ) -> None:
        """Measure MCAP channels and log-time coverage without ROS or a model."""
        summary = inspect_incident(manifest, reader)
        typer.echo(summary.model_dump_json() if as_json else diagnostics.render(summary))

    captures.register(app, recover, bundles)
    devices.register(app, reader)
    intake.register(app, reader)
    if motion_reader:
        motion_review.register(app, motion_reader)
    diagnostics.register(app, reader)

    def archive(db: Path) -> Archive:
        if archive_factory is None:
            raise RuntimeError("Archive not configured")
        return archive_factory(db)

    if workspace_factory and migrate:
        app.add_typer(commands(workspace_factory, migrate, archive), name="case")
    if workspace_factory and experiments:
        app.add_typer(
            experiment_commands(experiments, reader, workspace_factory, archive), name="experiment"
        )

    cloud.register(app, reader, cloud_factory)
    runtime.register(app, reader)
    investigations.register(app, investigator, archive)

    try:
        code = app(args=list(args), prog_name="nav2-triage", standalone_mode=False)
        return code if isinstance(code, int) else 0
    except InputError as exc:
        error = Failure(code=exc.code, message=str(exc), exit_code=2)
    except StoreError as exc:
        error = Failure(
            code=exc.code,
            message=str(exc),
            exit_code=2
            if exc.code
            in (
                "unknown_run",
                "invalid_database",
                "missing_database",
                "unsupported_database",
                "migration_required",
                "invalid_limit",
            )
            else 3,
        )
    except TyperException as exc:
        error = Failure(code="usage", message=exc.format_message(), exit_code=2)
    except OSError:
        error = Failure(code="io_error", message="Unable to access local file", exit_code=3)
    except Exception as exc:
        error = Failure(code="processing_error", message=type(exc).__name__, exit_code=3)
    if "--json" in args:
        typer.echo(error.model_dump_json())
    else:
        typer.echo(f"{error.code}: {error.message}", err=True)
    return error.exit_code

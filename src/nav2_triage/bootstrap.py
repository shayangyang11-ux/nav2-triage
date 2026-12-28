"""Composition root for the installed console script."""

import os
import secrets
import sys
from hashlib import sha256
from pathlib import Path
from threading import Lock

from nav2_triage.adapters.experiments.local import LocalTiming
from nav2_triage.adapters.experiments.navigation import LocalNavigation
from nav2_triage.adapters.models.cloud import gateway
from nav2_triage.adapters.models.navigation import OfflinePlanner, RemotePlanner
from nav2_triage.adapters.models.repair import SourcePlanner
from nav2_triage.adapters.models.scripted import ScriptedModel, choose
from nav2_triage.adapters.recording.db3 import read_db3
from nav2_triage.adapters.recording.launch import StaticLaunch
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.adapters.recording.recovery import recover_mcap
from nav2_triage.adapters.storage.bundles import ZipBundles
from nav2_triage.adapters.storage.campaigns import CampaignStore
from nav2_triage.adapters.storage.cases import CaseStore
from nav2_triage.adapters.storage.experiments import ExperimentStore
from nav2_triage.adapters.storage.git_project import LocalGit
from nav2_triage.adapters.storage.jobs import JobStore
from nav2_triage.adapters.storage.migration import LegacyStore
from nav2_triage.adapters.storage.packages import LocalPackages
from nav2_triage.adapters.storage.patches import LocalPatches
from nav2_triage.adapters.storage.sqlite import SQLiteStore
from nav2_triage.application.experiments.catalog import Catalog
from nav2_triage.application.experiments.dispatcher import Dispatcher
from nav2_triage.application.experiments.runtime import ExperimentHost
from nav2_triage.application.extensions import RecordingSources
from nav2_triage.application.history import Archive
from nav2_triage.application.inspect import load_document
from nav2_triage.application.investigate import Investigator
from nav2_triage.application.storage import StoreError
from nav2_triage.application.workbench.cases import Workbench
from nav2_triage.application.workbench.contracts import Migration
from nav2_triage.application.workbench.engineering import Engineering, Project
from nav2_triage.application.workbench.jobs import Runtime
from nav2_triage.interfaces.cli import execute
from nav2_triage.interfaces.repair_patch import render_patch


def local_engineering(path: Path, settings: Path) -> Engineering:
    project = load_document(settings, Project)
    catalog = None
    if project.catalog_sha256:
        with (settings.parent / "catalog.json").open("rb") as fp:
            raw = fp.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024 or sha256(raw).hexdigest() != project.catalog_sha256:
            raise StoreError("catalog_changed", "Engineering evidence digest mismatch")
        catalog = Catalog.model_validate_json(raw)
    repository = (settings.parent / project.repository).resolve()
    output = path.resolve().with_name(path.name + ".engineering")
    return Engineering(
        project,
        repository,
        output,
        LocalPatches(),
        LocalGit(),
        StaticLaunch(),
        SourcePlanner(),
        render_patch,
        catalog,
        Lock(),
    )


def local_runtime(
    path: Path, *, navigation_root: Path | None = None, advisor: str = "offline"
) -> Runtime:
    reader = RecordingSources({"ros2_mcap": McapReader()})
    investigator = Investigator(reader, ScriptedModel())
    queue = JobStore(path)
    dispatch = None
    if navigation_root:
        dispatch = Dispatcher(
            CampaignStore(queue.path.with_name(queue.path.name + ".navigation.sqlite")),
            LocalNavigation(navigation_root, queue.path.with_name(queue.path.name + ".navigation")),
            OfflinePlanner() if advisor == "offline" else RemotePlanner(advisor),
        )
    return Runtime(
        queue,
        Workbench(queue, LocalPackages(queue.path), reader),
        lambda job_id: Archive(investigator, queue.bound(job_id), choose),
        navigation=dispatch,
        experiments=ExperimentHost(ExperimentStore, LocalTiming())(
            queue.path.with_name(queue.path.name + ".experiments.sqlite")
        ),
    )


def main() -> int:
    reader = RecordingSources({"ros2_mcap": McapReader()})
    investigator = Investigator(reader, ScriptedModel())

    def archive(path: Path) -> Archive:
        return Archive(investigator, SQLiteStore(path), choose)

    def workspace(path: Path) -> Workbench:
        store = CaseStore(path)
        return Workbench(store, LocalPackages(store.path), reader)

    def migrate(source: Path, destination: Path) -> Migration:
        return LegacyStore(source).migrate(destination)

    def serve(path: Path, port: int, upgrade: bool) -> None:
        import uvicorn

        from nav2_triage.interfaces.http.app import create_app

        root = os.getenv("NAV2_TRIAGE_NAVIGATION_ROOT")
        runtime = local_runtime(
            path,
            navigation_root=Path(root) if root else None,
            advisor=os.environ.get("NAV2_TRIAGE_PLANNER", "offline"),
        )
        code = secrets.token_urlsafe(32)

        def ready() -> None:
            print(
                f"Workbench http://127.0.0.1:{port}/\nOne-time code: {code}",
                file=sys.stderr,
                flush=True,
            )

        settings = os.getenv("NAV2_TRIAGE_ENGINEERING")
        engineering = local_engineering(path, Path(settings)) if settings else None
        api = create_app(
            runtime, port=port, code=code, upgrade=upgrade, on_ready=ready, engineering=engineering
        )
        server = uvicorn.Server(
            uvicorn.Config(
                api,
                host="127.0.0.1",
                port=port,
                workers=1,
                proxy_headers=False,
                access_log=False,
                ws="none",
                timeout_graceful_shutdown=4,
            )
        )
        server.run()
        if not server.started:
            raise StoreError(
                "startup_failed", "Service failed to start. Check workspace and migration status"
            )

    return execute(
        sys.argv[1:],
        reader,
        investigator,
        archive,
        gateway,
        workspace,
        migrate,
        serve,
        recover_mcap,
        ZipBundles(),
        ExperimentHost(ExperimentStore, LocalTiming()),
        project=LocalGit(),
        launch=StaticLaunch(),
        source_planner=SourcePlanner(),
        patch_store=LocalPatches(),
        motion_reader=read_db3,
    )

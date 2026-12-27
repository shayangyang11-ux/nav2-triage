"""Session-protected experiments. No client-provided filesystem or execution settings."""

from typing import Annotated, Literal

from fastapi import APIRouter, Header, Query, Response
from fastapi.responses import HTMLResponse

from nav2_triage.application.experiments.contracts import Experiment
from nav2_triage.application.experiments.runtime import Experiments
from nav2_triage.application.workbench.contracts import Digest, RunId
from nav2_triage.application.workbench.experiments import (
    Approval,
    ExperimentDesk,
    ExperimentHistory,
    ExperimentPanel,
    Operation,
    Proposal,
    Tick,
)
from nav2_triage.application.workbench.jobs import Runtime
from nav2_triage.interfaces.experiment_report import render_experiment, render_plot
from nav2_triage.interfaces.http.navigation import navigation_routes

Match = Annotated[str, Header(alias="If-Match", pattern=r'^"[1-9][0-9]{0,15}"$')]


def experiment_routes(runtime: Runtime, jobs: Experiments) -> APIRouter:
    desk = ExperimentDesk(runtime, jobs)
    routes = APIRouter(prefix="/cases/{case_id}/runs/{run_id}/experiments")

    @routes.get("")
    def history(case_id: RunId, run_id: RunId) -> ExperimentHistory:
        return desk.history(case_id, run_id)

    @routes.get("/preview")
    def preview(
        case_id: RunId,
        run_id: RunId,
        version: Annotated[int, Query(ge=1)],
        tick_ms: Literal["10", "20", "50"] = "10",
    ) -> Proposal:
        tick: Tick = 10 if tick_ms == "10" else 20 if tick_ms == "20" else 50
        return desk.preview(case_id, run_id, version, tick)

    @routes.post("", status_code=201)
    def approve(
        case_id: RunId,
        run_id: RunId,
        approval: Approval,
        match: Match,
        key: Annotated[
            str, Header(alias="Idempotency-Key", pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}$")
        ],
    ) -> Experiment:
        return desk.approve(case_id, run_id, int(match[1:-1]), approval, key)

    @routes.get("/{identity}")
    def panel(case_id: RunId, run_id: RunId, identity: RunId) -> ExperimentPanel:
        return desk.panel(case_id, run_id, identity)

    @routes.get("/{identity}/report", response_class=HTMLResponse)
    def report(case_id: RunId, run_id: RunId, identity: RunId) -> HTMLResponse:
        job, data = desk.read(case_id, run_id, identity)
        return HTMLResponse(render_experiment(job, data.timing))

    @routes.get("/{identity}/plot", response_class=Response)
    def plot(case_id: RunId, run_id: RunId, identity: RunId) -> Response:
        job, data = desk.read(case_id, run_id, identity)
        return Response(render_plot(job, data.timing), media_type="image/svg+xml")

    @routes.post("/{identity}/{operation}")
    def control(
        case_id: RunId,
        run_id: RunId,
        identity: RunId,
        operation: Operation,
        match: Match,
        digest: Annotated[Digest, Header(alias="X-Plan-SHA256")],
    ) -> Experiment:
        # Synchronous FastAPI endpoints run off the event loop. The durable ledger
        # remains available to a second request for observation and cancellation.
        return desk.act(case_id, run_id, identity, operation, int(match[1:-1]), digest)

    routes.include_router(navigation_routes(desk, runtime.navigation))
    return routes

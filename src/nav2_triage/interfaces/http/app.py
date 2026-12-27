"""Versioned commands and read-only queries. No local path is accepted from HTTP."""

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, FastAPI, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError
from nav2_triage.application.workbench.contracts import (
    Case,
    CaseList,
    Digest,
    Evidence,
    Review,
    RunId,
)
from nav2_triage.application.workbench.engineering import (
    Engineering,
    EngineeringPanel,
    ReviewCommand,
)
from nav2_triage.application.workbench.jobs import Detail, Job, JobList, Runtime, Snapshot, Start
from nav2_triage.application.workbench.reviews import (
    Append,
    Comparison,
    Findings,
    Opinion,
    Submit,
    compare,
    findings,
    submit,
    verified,
)
from nav2_triage.application.workbench.timeline import Metric, Timeline, lookup, timeline
from nav2_triage.interfaces.http.events import subscribe
from nav2_triage.interfaces.http.experiments import experiment_routes
from nav2_triage.interfaces.http.imports import Inbox
from nav2_triage.interfaces.http.session import PREFIX, LocalBoundary, LocalSession, Ticket, problem

Key = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[a-zA-Z0-9._-]{1,128}$")]
Match = Annotated[str, Header(alias="If-Match", pattern=r'^"[1-9][0-9]{0,15}"$')]
Limit = Annotated[int, Query(ge=1, le=200)]


def _version(match: str) -> int:
    return int(match[1:-1])


def create_app(
    runtime: Runtime,
    *,
    port: int,
    code: str,
    upgrade: bool = False,
    on_ready: Callable[[], None] | None = None,
    engineering: Engineering | None = None,
) -> FastAPI:
    inbox = Inbox(runtime.bench)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        with runtime.serve(upgrade):
            if on_ready:
                on_ready()
            try:
                yield
            finally:
                inbox.close()

    api = FastAPI(
        title="Nav2 Triage Workbench",
        version="1.0.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=PREFIX + "/openapi.json",
    )
    session = LocalSession(port, code)
    api.add_middleware(LocalBoundary, session=session)
    routes = APIRouter(prefix=PREFIX)
    routes.include_router(inbox.routes())
    if runtime.experiments:
        routes.include_router(experiment_routes(runtime, runtime.experiments))
    queue = runtime.queue

    @api.exception_handler(InputError)
    @api.exception_handler(StoreError)
    async def controlled(request: Request, exc: InputError | StoreError) -> JSONResponse:
        status = 409
        if exc.code.startswith("unknown_") or exc.code == "evidence_not_found":
            status = 404
        elif exc.code in ("stale_case", "stale_experiment", "plan_changed"):
            status = 412
        elif exc.code in ("busy", "unavailable", "queue_full", "sandbox_unavailable"):
            status = 503
        elif isinstance(exc, StoreError):
            status = 500
        return problem(request, status, exc.code, str(exc))

    @api.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        return problem(
            request, 422, "invalid_request", "Check IDs, command fields and required headers"
        )

    @api.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        return problem(request, exc.status_code, "http_error", "Unsupported request")

    @api.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        return problem(request, 500, "internal_error", "Local operation failed")

    @routes.post("/session", response_model=Ticket)
    async def login(request: Request, response: Response) -> Ticket | JSONResponse:
        return session.exchange(request, response)

    @routes.get("/session")
    def ticket() -> Ticket:
        return session.ticket()

    @routes.get("/health")
    def health() -> dict[str, bool]:
        if not runtime.ready:
            raise StoreError("unavailable", "Worker is not ready")
        return {"ready": True}

    @routes.get("/cases")
    def cases(limit: Limit = 50) -> CaseList:
        return runtime.bench.repository.recent(limit)

    @routes.get("/cases/{case_id}")
    def detail(case_id: RunId, response: Response) -> Detail:
        current = queue.detail(case_id)
        response.headers["ETag"] = f'"{current.case.version}"'
        return current

    @routes.post("/cases/{case_id}/revisions", status_code=201)
    def append(case_id: RunId, command: Append, key: Key, match: Match) -> Case:
        return inbox.append(runtime, case_id, _version(match), key, command)

    @routes.post("/cases/{case_id}/reviews", status_code=201)
    def review(case_id: RunId, command: Submit, key: Key, match: Match) -> Review:
        return submit(runtime, case_id, _version(match), key, command)

    @routes.post("/cases/{case_id}/reopen", status_code=201)
    def reopen(case_id: RunId, command: Opinion, key: Key, match: Match) -> Review:
        return submit(runtime, case_id, _version(match), key, command)

    @routes.get("/cases/{case_id}/compare")
    def comparison(case_id: RunId, left: RunId, right: RunId) -> Comparison:
        return compare(runtime, case_id, left, right)

    @routes.get("/cases/{case_id}/findings/{run_id}")
    def result(case_id: RunId, run_id: RunId) -> Findings:
        return findings(queue.detail(case_id), verified(runtime, case_id, run_id))

    engineering_path = "/cases/{case_id}/runs/{run_id}/engineering"

    @routes.get(engineering_path)
    def engineering_panel(case_id: RunId, run_id: RunId) -> EngineeringPanel:
        if not engineering:
            return EngineeringPanel(stage="disabled")
        return engineering.panel(runtime, case_id, run_id)

    @routes.post(engineering_path + "/prepare")
    def prepare_patch(case_id: RunId, run_id: RunId, match: Match) -> EngineeringPanel:
        if not engineering:
            raise InputError("engineering_disabled", "No local project configured")
        return engineering.panel(runtime, case_id, run_id, _version(match))

    @routes.post(engineering_path + "/decision")
    def decide_patch(
        case_id: RunId, run_id: RunId, match: Match, command: ReviewCommand
    ) -> EngineeringPanel:
        if not engineering:
            raise InputError("engineering_disabled", "No local project configured")
        return engineering.panel(runtime, case_id, run_id, _version(match), command)

    @routes.get("/jobs")
    def jobs(case_id: RunId | None = None, limit: Limit = 50) -> JobList:
        return queue.recent_jobs(case_id, limit)

    @routes.get("/jobs/{job_id}")
    def get_job(job_id: RunId) -> Job:
        return queue.get_job(job_id)

    @routes.post("/revisions/{revision_id}/runs", status_code=202)
    def start(
        revision_id: RunId, key: Key, match: Match, response: Response, command: Start | None = None
    ) -> Job:
        job = runtime.submit(
            "start", revision_id, _version(match), key, (command or Start()).limits
        )
        response.headers["Location"] = PREFIX + "/jobs/" + job.job_id
        return job

    @routes.post("/jobs/{job_id}/cancel")
    def cancel(job_id: RunId, key: Key) -> Job:
        return queue.cancel_job(job_id, key)

    @routes.post("/runs/{run_id}/resume", status_code=202)
    def resume(run_id: RunId, key: Key, match: Match, response: Response) -> Job:
        job = runtime.submit("resume", run_id, _version(match), key)
        response.headers["Location"] = PREFIX + "/jobs/" + job.job_id
        return job

    @routes.get("/runs/{run_id}")
    def snapshot(run_id: RunId) -> Snapshot:
        return queue.snapshot(run_id)

    @routes.get(
        "/runs/{run_id}/events",
        response_class=StreamingResponse,
        responses={
            200: {"content": {"text/event-stream": {}}},
            204: {"description": "Already complete"},
        },
    )
    async def events(
        request: Request,
        run_id: RunId,
        after: Annotated[int, Query(ge=0, le=999999999999)] = 0,
        last_event_id: Annotated[str | None, Header()] = None,
    ) -> Response:
        return await subscribe(runtime, request, run_id, after, last_event_id)

    @routes.get("/runs/{run_id}/timeline")
    def signals(
        run_id: RunId,
        metric: Metric = "linear_x",
        pixels: Annotated[int, Query(ge=64, le=4096)] = 1000,
    ) -> Timeline:
        return timeline(runtime, run_id, metric, pixels)

    @routes.get("/runs/{run_id}/evidence/{evidence_id}")
    def evidence(run_id: RunId, evidence_id: Digest) -> Evidence:
        return lookup(runtime, run_id, evidence_id)

    api.include_router(routes)
    static = Path(__file__).with_name("static")
    if static.is_dir():
        api.mount("/", StaticFiles(directory=static, html=True), name="workbench")
    return api

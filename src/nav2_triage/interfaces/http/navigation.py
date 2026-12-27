"""Read-only preview and explicit, session-bound simulation commands."""

from typing import Annotated

from fastapi import APIRouter, Header
from fastapi.responses import HTMLResponse

from nav2_triage.application.experiments.campaign import Action, Campaign, CampaignView, select_pair
from nav2_triage.application.experiments.dispatcher import Dispatcher
from nav2_triage.application.ports import InputError
from nav2_triage.application.workbench.contracts import Digest, RunId
from nav2_triage.application.workbench.experiments import ExperimentDesk
from nav2_triage.interfaces.navigation_report import render


def navigation_routes(desk: ExperimentDesk, host: Dispatcher | None) -> APIRouter:
    routes = APIRouter(prefix="/{identity}/navigation")

    def view(cid: str, rid: str, identity: str, *, verify: bool = False) -> CampaignView:
        panel = desk.panel(cid, rid, identity)
        empty = CampaignView(proposal=None, plan_sha256=None, job=None)
        if not host or not panel.navigation or not panel.feedback:
            return empty
        current = host.ledger.read(identity)
        if current:
            if current.plan.case_id != cid or current.plan.basis != panel.feedback:
                raise InputError("plan_changed", "Original evidence changed")
            if verify and current.rounds:
                for index in range(len(current.rounds)):
                    host.runner.verify(current, index)
            return CampaignView(proposal=current.plan, plan_sha256=current.plan_sha256, job=current)
        try:
            proposal = select_pair(cid, panel.feedback, host.runner.digest())
        except InputError as exc:
            if exc.code == "unsupported_threshold":
                return empty
            raise
        guided = (
            select_pair(cid, panel.feedback, proposal.runner_sha256, host.planner.spec)
            if host.planner
            else None
        )
        return CampaignView(
            proposal=proposal,
            plan_sha256=proposal.digest(),
            job=None,
            guided=guided,
            guided_sha256=guided.digest() if guided else None,
        )

    @routes.get("")
    def preview_navigation(case_id: RunId, run_id: RunId, identity: RunId) -> CampaignView:
        return view(case_id, run_id, identity, verify=True)

    @routes.post("/{operation}")
    def control_navigation(
        case_id: RunId,
        run_id: RunId,
        identity: RunId,
        operation: Action,
        digest: Annotated[Digest, Header(alias="X-Plan-SHA256")],
        match: Annotated[str, Header(alias="If-Match", pattern=r'^"(0|[1-9][0-9]{0,15})"$')],
    ) -> Campaign:
        preview = view(case_id, run_id, identity)
        if not host or not preview.proposal:
            raise InputError("unavailable", "No qualified simulation runner")
        plan = preview.guided if operation == "guide" and not preview.job else preview.proposal
        if not plan:
            raise InputError("unavailable", "Planner unavailable")
        return host.control(plan, operation, digest, int(match[1:-1]))

    @routes.get("/rounds/{number}", response_class=HTMLResponse)
    def navigation_report(
        case_id: RunId, run_id: RunId, identity: RunId, number: int
    ) -> HTMLResponse:
        job = view(case_id, run_id, identity).job
        if not host or not job or not 1 <= number <= len(job.rounds):
            raise InputError("unknown_round", "No such navigation round")
        trace = host.runner.verify(job, number - 1)
        report = render(
            job.rounds[number - 1].receipt,
            trace,
            job.thresholds()[number - 1],
            local_links=False,
        )
        return HTMLResponse(report)

    return routes

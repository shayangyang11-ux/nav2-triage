"""Render launch provenance separately from the observed incident."""

import re
from html import escape
from pathlib import Path
from typing import Annotated

import typer

from nav2_triage.application.launch_trace import (
    LaunchReader,
    LaunchTrace,
    Resolution,
    prepare_launch,
)
from nav2_triage.application.monitor_readback import RuntimeReview, review_readback
from nav2_triage.application.ports import InputError, RecordingReader
from nav2_triage.application.project_diff import ProjectReader, validate_project_path
from nav2_triage.application.repair_advice import RepairAdvice, advise
from nav2_triage.application.repair_patch import (
    PatchStore,
    check_location,
    initial_status,
    prepare_patch,
)
from nav2_triage.application.repair_plan import PlanningModel, RepairPlan, plan_repair
from nav2_triage.interfaces import repair_advice, repair_patch, repair_plan
from nav2_triage.interfaces.monitor_readback import runtime_summary
from nav2_triage.interfaces.parameter_diff import cell, render
from nav2_triage.interfaces.report import save_html


def _row(trace: LaunchTrace, item: Resolution) -> str:
    history: list[str] = []
    for idx, write in enumerate(item.definitions):
        file = trace.inputs.layers[write.layer - 1].file
        label = f"{escape(file)} · L{write.line}　{escape(write.literal)}"
        if idx == len(item.definitions) - 1:
            history.append(f"<b>{label}</b>")
        else:
            history.append(f"<small><s>{label}</s></small>")
    return (
        f"<tr><th>{escape(item.field)}<small>{escape(item.key)}</small></th>"
        f"<td>{''.join(history) or 'Jazzy 默认值'}</td>"
        f"<td>{cell(item.field, item.result)}</td></tr>"
    )


def render_trace(
    trace: LaunchTrace,
    runtime: RuntimeReview | None = None,
    *,
    advice: RepairAdvice | None = None,
    plan: RepairPlan | None = None,
) -> str:
    info = trace.inputs
    diff = trace.parameters
    kind = {"yaml": "节点参数", "inline": "内联设置", "other_node": "节点不匹配 · 跳过"}
    layers = "".join(
        f"<li>启动文件 L{s.launch_line}　{escape(s.file)}　·　{kind[s.kind]}"
        f"<small>{s.sha256}</small></li>"
        for s in info.layers
    )
    selected = diff.candidate.review.selected_source
    focus = {c.field for c in diff.changes}
    focus.add("node.source_timeout_ns")
    if selected:
        focus.add(f"source.{selected}.timeout_ns")
    active: list[str] = []
    other: list[str] = []
    for item in trace.resolutions:
        rows = active if item.field in focus or len(item.definitions) > 1 else other
        rows.append(_row(trace, item))
    title = "需复核" if trace.review_required else "已核对字段相符"
    summary = f"""<section class="revision"><b>{title}　·　静态解析</b>
    <h2>{escape(info.launch)}</h2><code>Git　{info.commit}</code>
    <p>仅比较启动声明与工单快照。未执行启动文件或读取在线参数。</p></section>"""
    head = (
        "<thead><tr><th>字段与参数键</th><th>赋值顺序 · 原始值</th><th>推算结果</th></tr></thead>"
    )
    section = f"""<section class="revision"><h2>来源与覆盖顺序</h2>
    <p>删除线表示被后续赋值覆盖。源级超时单独设置时优先于节点默认值。</p>
    <table>{head}<tbody>{"".join(active)}</tbody></table>
    <details><summary>其他受支持的字段 · {len(other)}</summary>
    <table>{head}<tbody>{"".join(other)}</tbody></table></details>
    <details><summary>按加载顺序核对输入 · {len(info.layers)} 层</summary>
    <code>启动文件 SHA-256　{info.launch_sha256}</code><ol>{layers}</ol></details></section>"""
    if runtime:
        summary = runtime_summary(runtime) + summary
    if advice:
        summary = repair_advice.summary(advice) + summary
    if plan:
        summary = repair_plan.summary(plan) + summary
    return render(
        diff,
        project_summary=summary,
        source_sections=section,
        launch=True,
        runtime=runtime is not None,
    )


def register_launch_trace(
    app: typer.Typer,
    reader: RecordingReader,
    project: ProjectReader,
    parser: LaunchReader,
    planner: PlanningModel | None = None,
    patch_store: PatchStore | None = None,
) -> None:
    @app.command("launch-trace")
    def launch_trace_command(
        manifest: Path,
        repository: Path,
        launch: Annotated[
            str, typer.Option("--launch", help="Repository-relative XML or Python launch file.")
        ],
        revision: Annotated[str, typer.Option("--revision")] = "HEAD",
        advice: Annotated[
            bool,
            typer.Option(
                "--advice", help="Build a read-only repair proposal or an evidence request."
            ),
        ] = False,
        plan_source: Annotated[
            list[str] | None,
            typer.Option(
                "--plan-source",
                help="Review up to eight pinned rclpy source paths. Repeat for each file. Implies --advice.",
            ),
        ] = None,
        patch_workspace: Annotated[
            Path | None,
            typer.Option(
                "--patch-workspace",
                help="Create an isolated patch preview outside the inspected repository. Requires --plan-source.",
            ),
        ] = None,
        runtime: Annotated[
            Path | None, typer.Option("--runtime", help="Offline monitor-readback/v1 file.")
        ] = None,
        same_clock: Annotated[
            bool,
            typer.Option(
                "--same-clock", help="Confirm probe and MCAP share the same system time axis."
            ),
        ] = False,
        share: Annotated[
            list[str] | None,
            typer.Option("--share", help="Map package=directory within the selected commit."),
        ] = None,
        html: Annotated[Path | None, typer.Option("--html")] = None,
        as_json: Annotated[bool, typer.Option("--json")] = False,
    ) -> int:
        """Trace declared launch overrides without starting the ROS graph."""
        shares: dict[str, str] = {}
        for item in share or ():
            name, _, folder = item.partition("=")
            if not re.fullmatch(r"[A-Za-z_]\w*", name, re.ASCII) or not folder or name in shares:
                raise InputError("invalid_share", "Use one package=directory mapping per package")
            if folder != ".":
                validate_project_path(folder + "/package.xml", {".xml"})
            shares[name] = folder
        if same_clock and not runtime:
            raise InputError("missing_readback", "--same-clock requires --runtime")
        if patch_workspace:
            if not plan_source or not patch_store or html:
                raise InputError(
                    "patch_usage",
                    "Use --plan-source with --patch-workspace. The workspace includes review.html, omit --html",
                )
            check_location(patch_workspace, repository)
        context = prepare_launch(
            manifest, repository, revision, launch, shares, reader, project, parser
        )
        result = context.trace
        review = review_readback(context, runtime, same_clock=same_clock) if runtime else None
        recommendation = advise(context, review) if advice or plan_source else None
        plan = (
            plan_repair(recommendation, repository, project, tuple(plan_source), planner)
            if recommendation and plan_source
            else None
        )
        if patch_workspace and patch_store and plan and plan.target:
            bundle = prepare_patch(plan, repository, project)
            patch_store.create(patch_workspace, bundle, repair_patch.render_patch(bundle))
            repair_patch.emit(initial_status(bundle.preview), as_json)
            return 1
        if patch_workspace and not as_json:
            typer.echo("No isolated candidate created. See the planning decision below.")
        if html:
            save_html(html, render_trace(result, review, advice=recommendation, plan=plan))
        if as_json:
            typer.echo((plan or recommendation or review or result).model_dump_json())
        else:
            if plan:
                typer.echo(f"{plan.schema_version} | {plan.status} | review only")
                for line in repair_plan.lines(plan):
                    typer.echo(line)
            if recommendation:
                typer.echo(f"{recommendation.policy} | {recommendation.status} | review only")
                for text in repair_advice.lines(recommendation) + repair_advice.tasks(
                    recommendation
                ):
                    typer.echo(text)
            title = "launch and readback" if review else "static launch only"
            typer.echo(f"{result.inputs.commit} | {result.inputs.node} | {title}")
            if review:
                typer.echo(
                    f"time={review.timing} version={review.version_declaration} commit={review.commit_declaration}"
                )
                for item in review.rows:
                    if item.status != "same":
                        typer.echo(
                            f"{item.field} | {item.risk or item.status} | launch={item.launch} observed={item.observed}"
                        )
            typer.echo(result.parameters.impact)
            for row in result.resolutions:
                if len(row.definitions) > 1 or row.field.endswith("timeout_ns"):
                    chain = " -> ".join(
                        f"{result.inputs.layers[d.layer - 1].file}:{d.line}={d.literal}"
                        for d in row.definitions
                    )
                    typer.echo(f"{row.field} | {chain} | {row.result.origin}")
            for flag in result.parameters.attention:
                typer.echo(f"Review: {flag}")
        if plan and plan.status == "planner_failed":
            return 3
        if recommendation and recommendation.status != "no_change":
            return 1
        return int((review or result).review_required)

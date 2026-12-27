"""Render an immutable review page. Current selection is queried from the workspace."""

from html import escape
from pathlib import Path
from typing import Annotated

import typer

from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import ProjectReader
from nav2_triage.application.repair_patch import (
    Candidate,
    PatchStatus,
    PatchStore,
    review_patch,
)
from nav2_triage.interfaces.parameter_diff import ms

_STYLE = """
*{box-sizing:border-box}body{margin:0;background:#f2f5f7;color:#18354a;font:15px/1.65 system-ui,sans-serif}
main{max-width:1040px;width:94%;margin:36px auto}header,section{border-radius:12px;padding:22px 26px;margin-bottom:16px}
header{background:#102d40;color:#fff}header b{color:#80e4d0;letter-spacing:2px;font-size:12px}
h1{font-size:26px;margin:9px 0}h2{font-size:18px;margin:0 0 8px}p{margin:6px 0}
section{background:white;border:1px solid #d9e3e9}small{color:#526879}header small{color:#c4d6e1}
span{float:right;border-radius:5px;background:#ffe4aa;color:#6a3902;padding:3px 10px;font-size:13px}
code{font:13px/1.7 ui-monospace,Consolas,monospace;display:block;overflow-wrap:anywhere}
.grid{display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(min(265px,100%),1fr))}
.grid b{display:block;font-size:22px;color:#00675c}pre{overflow:auto;background:#f5f8fa;border-radius:6px}
pre code{padding:1px 12px;white-space:pre;min-width:max-content;tab-size:4}
.minus{background:#ffe2df;color:#862327}.meta{background:#e4edf5;color:#395d79}
summary{cursor:pointer;font-weight:bold}details code{margin:5px 0}li{margin-bottom:6px}
@media(max-width:550px){header,section{padding:15px}span{float:none;display:block;width:fit-content}}
"""


def render_patch(bundle: Candidate) -> str:
    preview = bundle.preview
    plan = preview.plan
    target, proposal, event = plan.target, plan.advice.proposal, plan.advice.event_check
    if not target or not proposal or not event:
        raise InputError("patch_gate", "Missing review target")
    site = target.site
    rows: list[str] = []
    for i, line in enumerate(bundle.diff.decode().splitlines()):
        kind = "meta" if i < 4 else "minus" if line.startswith("-") else "context"
        rows.append(f'<code class="{kind}">{escape(line)}</code>')
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>隔离补丁复核 · Nav2 Triage</title><style>{_STYLE}</style><main>
<header><span>仅供离线试验</span><b>NAV2 TRIAGE　 /　 PATCH REVIEW</b>
<h1>保留每帧扫描的采集时间</h1>
<p>{escape(site.node)}　→　{escape(site.topic)}　·　{escape(site.symbol)}</p>
<small>生成时快照　·　未运行候选代码　·　当前审核状态请用 patch-review 查询</small></header>
<div class="grid"><section><small>事件时的扫描年龄</small><b>{ms(event.age_ns)}</b>连续 {event.same_stamp_count} 帧共用时间戳</section>
<section><small>保留源级超时</small><b>{ms(proposal.keep_timeout_ns)}</b>启动与保护配置保持原样</section>
<section><small>影响范围</small><b>1 个文件　删除 1 行</b>仅删除缓存时间覆盖语句</section></div>
<section><h2>{escape(site.file.path)}　·　L{site.stamp_line}</h2>
<small>Git　{plan.launch.inputs.commit}</small>
<pre>{"".join(rows)}</pre>
<p>删除后直接发布收到的消息。首次缓存逻辑仍保留。此修改无法解决上游旧帧或时钟不同步问题。</p></section>
<section><h2>审核与撤回</h2>
<ol><li>先核对实际部署、订阅来源、原始采集时间和时钟。缺少证据时保留基线。</li>
<li>核对下方审核 ID 与差异。批准仅选用隔离候选。拒绝或撤回后选用基线。</li>
<li>后续复现原停车并用同一输入验证恢复。再检查正常、断流、过期帧和障碍物场景。</li></ol>
<small>审核 ID</small><code>{preview.review_id}</code>
<details><summary>原始证据与文件摘要</summary>
<code>事件　{target.monitor_id}</code><code>扫描　{target.scan_id}</code>
<code>基线　{site.file.sha256}</code><code>候选　{preview.candidate_sha256}</code>
<code>差异　{preview.diff_sha256}</code></details></section></main></html>"""


def emit(status: PatchStatus, as_json: bool) -> None:
    if as_json:
        typer.echo(status.model_dump_json())
        return
    typer.echo(f"review_id={status.review_id}")
    if not status.history:
        typer.echo("pending | inspect review.html before deciding")
    typer.echo(f"active={status.active_file} | isolated offline test only")
    for item in status.history:
        typer.echo(f"{item.recorded_at.isoformat()} | {item.reviewer} | {item.decision}")


def register_patch_review(app: typer.Typer, project: ProjectReader, store: PatchStore) -> None:
    @app.command("patch-review")
    def command(
        workspace: Path,
        decision: Annotated[
            str, typer.Option(help="status, approve, reject or withdraw")
        ] = "status",
        reviewer: Annotated[str, typer.Option(help="Local reviewer ID")] = "",
        expected: Annotated[
            str, typer.Option("--expected", help="Full ID from the reviewed preview")
        ] = "",
        repository: Annotated[
            Path | None, typer.Option(help="Git project for approval revalidation")
        ] = None,
        confirm_clock: Annotated[bool, typer.Option("--confirm-acquisition-clock")] = False,
        as_json: Annotated[bool, typer.Option("--json")] = False,
    ) -> int:
        """Inspect or decide on one isolated candidate. Never writes to the source checkout."""
        bundle, html, status = store.read(workspace)
        if decision == "status":
            if reviewer or expected or confirm_clock or repository:
                raise InputError("patch_usage", "Specify a decision when providing review options")
        elif decision in ("approve", "reject", "withdraw"):
            if decision == "approve" and html != render_patch(bundle):
                raise InputError("patch_report", "The review report differs from the preview")
            status = review_patch(
                workspace,
                store,
                project,
                bundle,
                status,
                decision,
                reviewer,
                expected,
                confirm_clock=confirm_clock,
                repository=repository,
            )
        else:
            raise InputError("patch_usage", "Use status, approve, reject or withdraw")
        emit(status, as_json)
        return 0

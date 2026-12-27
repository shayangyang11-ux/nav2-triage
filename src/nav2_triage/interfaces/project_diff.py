"""Local operator entry point for reviewing selected Git files against incident evidence."""

from html import escape
from pathlib import Path
from typing import Annotated

import typer

from nav2_triage.application.ports import RecordingReader
from nav2_triage.application.project_diff import (
    ProjectDiff,
    ProjectReader,
    SourceDiff,
    compare_project,
)
from nav2_triage.interfaces.parameter_diff import render
from nav2_triage.interfaces.report import save_html

_LABELS = {"added": "新增", "deleted": "删除", "changed": "修改", "unchanged": "一致"}
_CUES = {"timestamp": "时间戳", "timeout": "源超时", "source": "选中来源", "protection": "停车区域"}


def _source(item: SourceDiff) -> str:
    rows: list[str] = []
    for edit in item.lines:
        sign = "- A" if edit.side == "base" else "+ B"
        cues = " · ".join(_CUES[c] for c in edit.cues)
        rows.append(
            f'<tr class="{edit.side}"><td>{sign}　L{edit.line}</td>'
            f"<td><code>{escape(edit.text)}</code></td><td><b>{cues}</b></td></tr>"
        )
    table = ""
    if rows:
        table = (
            "<table><thead><tr><th>版本与行号</th><th>变更行</th><th>复核线索</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table>"
        )
    return f"""<section class="revision"><h2>{escape(item.path)}　·　{_LABELS[item.status]}</h2>
    {table}<details><summary>源码 SHA-256</summary>A　{item.base_sha256 or "无"}<br>
    B　{item.candidate_sha256 or "无"}</details></section>"""


def render_project(result: ProjectDiff) -> str:
    changed = sum(s.status != "unchanged" for s in result.sources)
    label = "需要人工复核" if result.review_required else "所选文件一致"
    summary = f"""<section class="revision"><b>{label}</b>
    <h2>已选源码变更 {changed} / {len(result.sources)}　·　配置字段变更 {len(result.parameters.changes)}</h2>
    <code>A　{result.base_commit}</code><code>B　{result.candidate_commit}</code>
    <p>{escape(result.config)}　·　A 与工单快照逐字节一致</p>
    <small>仅检查指定文件。提交与实际部署的关系需另行核实。变更行的文本匹配可能命中注释。源码标注不参与停车归因。</small>
    </section>"""
    return render(
        result.parameters,
        project_summary=summary,
        source_sections="".join(_source(s) for s in result.sources),
    )


def register_project_diff(
    app: typer.Typer, reader: RecordingReader, project: ProjectReader
) -> None:
    @app.command("project-diff")
    def project_diff_command(
        manifest: Path,
        repository: Path,
        base: Annotated[str, typer.Option("--base", help="Commit matching the incident YAML.")],
        candidate: Annotated[str, typer.Option("--candidate", help="Candidate commit or branch.")],
        config: Annotated[str, typer.Option("--config", help="YAML path from repository root.")],
        source: Annotated[
            list[str] | None,
            typer.Option(
                "--source",
                help="Include edited lines from this source file. Repeat for more files.",
            ),
        ] = None,
        html: Annotated[Path | None, typer.Option("--html")] = None,
        as_json: Annotated[bool, typer.Option("--json")] = False,
    ) -> int:
        """Review committed configuration and selected source edits against one recording."""
        result = compare_project(
            manifest, repository, base, candidate, config, tuple(source or ()), reader, project
        )
        if html:
            save_html(html, render_project(result))
        if as_json:
            typer.echo(result.model_dump_json())
        else:
            typer.echo(f"{result.base_commit} -> {result.candidate_commit}")
            typer.echo(f"{result.config} | {result.parameters.impact}")
            for item in result.sources:
                typer.echo(f"{item.path} | {item.status} | {len(item.lines)} edited lines")
            for flag in result.parameters.attention:
                typer.echo(f"Review: {flag}")
            typer.echo("Review required" if result.review_required else "Selected files identical")
        return 1 if result.review_required else 0

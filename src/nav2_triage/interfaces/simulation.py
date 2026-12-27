"""Operator commands for external, lockstep scan simulation evidence."""

from html import escape
from pathlib import Path
from typing import Annotated

import typer

from nav2_triage.application.experiments.simulation import CaptureIndex, SimulationReview, plan
from nav2_triage.application.experiments.simulation_review import review
from nav2_triage.application.experiments.suite import EXIT_CODES, TimingSuite
from nav2_triage.application.inspect import load_document
from nav2_triage.application.ports import InputError, RecordingReader

Output = Annotated[Path, typer.Option("--output", "-o")]


def render(report: SimulationReview) -> str:
    source = "合成演练" if report.origin == "synthetic" else "外部仿真录制 · 来源由提交者声明"
    arms = {
        "original": "原始时序",
        "candidate": "调整时序",
        "normal": "正常供数",
        "blackout": "断流保护",
        "delayed": "过期帧保护",
        "obstacle": "障碍物保护",
    }
    if any(o.arm == "obstacle" for o in report.observations):
        arms.update(original="旧版适配器", candidate="新版适配器")
    labels = {
        "passed": "符合",
        "regression": "不符合",
        "not_reproduced": "未复现",
        "infra_error": "环境错误",
    }
    rows: list[str] = []
    for item in report.observations:
        expected = {
            "invalid_source_stop": "无效源停车",
            "forward": "保持输入指令",
            "obstacle_stop": "保护区停车",
        }[item.expected]
        outputs = ", ".join(str(p.output_ordinal) for p in item.probes) or "—"
        monitor = ", ".join(str(p.monitor_ordinal) for p in item.probes) or "—"
        details = "".join(
            f"<p>{p.tick_ns} ns<br>扫描 #{p.scan_ordinal}　年龄 {int(p.age_ns) / 1e6:g} ms<br>"
            f"监测器 #{p.monitor_ordinal}　动作 {p.monitor.action_type} {escape(p.monitor.polygon_name)}<br>"
            f"输出 #{p.output_ordinal}　({p.output.linear_x_m_s:g}, {p.output.linear_y_m_s:g}, {p.output.angular_z_rad_s:g})</p>"
            for p in item.probes
        )
        rows.append(f"""<tr><td>{escape(item.case)}<small>{arms[item.arm]}</small></td>
<td>{expected}</td><td><details><summary>{len(item.probes)} / 2</summary>{details}</details></td><td>{outputs}<small>监测器 #{monitor}</small></td>
<td><b class="{item.status}">{labels[item.status]}</b><small>{escape(item.reason)}</small></td>
<td><details><summary>{item.recording_sha256[:12]}</summary><code>{item.recording_sha256}</code></details></td></tr>""")
    passed = sum(row.status == "passed" for row in report.observations)
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline'">
<title>仿真录制复核 · Nav2 Triage</title><style>
body{{background:#f1f5f8;color:#15354a;font:15px/1.55 system-ui,sans-serif;margin:0}}
main{{max-width:1080px;margin:3vh auto;padding:16px}}
header,section{{border-radius:14px;padding:22px;margin-bottom:16px;background:white;overflow:auto}}
header{{background:#132f42;color:white}}h1{{margin:10px 0}}aside{{float:right;text-align:right}}
strong{{display:block;font-size:28px}}table{{width:100%;white-space:nowrap;text-align:left;border-collapse:collapse}}
th,td{{padding:12px;border-bottom:1px solid #e1e9ef}}th,small,footer{{color:#536a7b}}small{{display:block}}
b{{background:#ffe7d9;color:#923811;padding:3px 9px;border-radius:6px}}.passed{{background:#d1f6e8;color:#075947}}
summary{{cursor:pointer}}code{{white-space:normal;overflow-wrap:anywhere}}details{{max-width:230px;white-space:normal}}
</style><main><header><aside><strong>{passed} / {len(rows)}</strong>{labels[report.status]}</aside>
NAV2 TRIAGE　 /　 SCAN BENCH<h1>仿真录制复核</h1>{source}　·　{escape(report.simulator)}　/　{escape(report.nav2)}</header>
<section><table><thead><tr><th>用例与分组</th><th>预期响应</th><th>核对点</th><th>输出消息序号</th><th>判定</th><th>录制摘要</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></section>
<p>仅核对录制中的两个指定时刻。消息序号按通道从 0 开始计数。此报告不证明仿真环境身份、独立复现或实车安全。</p>
<footer>计划 SHA-256　<code>{report.plan_sha256}</code><br>索引 SHA-256　<code>{report.index_sha256}</code></footer></main></html>"""


def register(app: typer.Typer, reader: RecordingReader) -> None:
    @app.command()
    def simulation_plan(suite: Path, output: Output) -> None:
        """Export exact input schedules and required probe times. Never start a simulator."""
        package = plan(load_document(suite, TimingSuite))
        if output.exists():
            raise InputError("output_exists", "Choose a new plan directory")
        output.mkdir(parents=True, exist_ok=False)
        with (output / "plan.json").open("x", encoding="utf-8", newline="\n") as f:
            f.write(package.model_dump_json(indent=2) + "\n")
        typer.echo(
            f"{len(package.trials)} planned trials | SHA-256 {package.digest()} | {output / 'plan.json'}"
        )

    @app.command()
    def simulation_review(
        suite: Path,
        captures: Path,
        output: Output,
        as_json: Annotated[bool, typer.Option("--json")] = False,
    ) -> int:
        """Rebuild the schedule locally and inspect matching ROS 2 MCAP clips."""
        if output.exists():
            raise InputError("output_exists", "Choose a new review directory")
        package = plan(load_document(suite, TimingSuite))
        index = load_document(captures, CaptureIndex)
        result = review(package, index, captures.resolve().parent, reader)
        output.mkdir(parents=True, exist_ok=False)
        for name, body in (
            ("index.html", render(result)),
            ("review.json", result.model_dump_json(indent=2)),
        ):
            with (output / name).open("x", encoding="utf8", newline="\n") as f:
                f.write(body + "\n")
        if as_json:
            typer.echo(result.model_dump_json())
        else:
            typer.echo(
                f"Recording only | {index.origin} | {result.status} | {output / 'index.html'}"
            )
            for row in result.observations:
                typer.echo(f"{row.case} | {row.arm} | {row.status} | {row.reason}")
        return EXIT_CODES[result.status]

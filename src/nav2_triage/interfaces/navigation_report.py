"""Offline, self-contained chart from re-decoded simulation evidence."""

from html import escape

from nav2_triage.application.experiments.navigation import MissionReceipt, Trace

LABELS = {
    "normal": "正常行驶",
    "freeze": "时间戳冻结",
    "restore": "恢复更新",
    "blackout": "扫描断流",
    "resume": "恢复导航",
}


def parameter_section(trace: Trace, receipt: MissionReceipt) -> str:
    source = trace.origin
    if not source:
        return ""
    lines = ""
    if not source.current_sha256:
        status = "当前执行器文件不可用"
    elif source.approved_sha256 != source.current_sha256:
        status = "当前执行器与批准版本不同。已隐藏源码位置"
    elif not source.generator_line or not source.reader_line:
        status = "执行器版本一致。无法唯一定位源码"
    else:
        status = "执行器版本一致"
        lines = f"""<p>参数生成　<code>scripts/navigation_bench/stack.py:{source.generator_line}</code>
       　　 回读请求　<code>scripts/navigation_bench/worker.py:{source.reader_line}</code></p>"""
    suffix = f":{source.config_line}" if source.config_line else ""
    return f"""<section><b>参数追溯 · collision_monitor.source_timeout</b>
    <p>实验配置　<code>capture/nav2.yaml{suffix}</code>　{source.configured_s:g} s
    节点回读　<code>capture/environment.json → effective</code>　{source.effective_s:g} s</p>
    <p>{status}。仅追溯本次仿真使用的配置与脚本。</p>{lines}
    <details style="overflow-wrap:anywhere"><summary>核对 SHA-256</summary>
    <p>批准执行器　{source.approved_sha256}<br>当前执行器　{source.current_sha256 or "—"}
    <br>配置快照　{receipt.params_sha256}<br>环境回读　{receipt.environment_sha256}
    <br>原始录制　{receipt.recording_sha256}</p></details></section>"""


def render(
    receipt: MissionReceipt, trace: Trace, timeout_ms: int = 400, *, local_links: bool = True
) -> str:
    start = receipt.segments[0].start_ms
    end = trace.events[-1][0]

    def x(t: int) -> float:
        return 64 + 936 * (t - start) / (end - start)

    def line(values: list[tuple[int, float]], base: int, scale: int, color: str) -> str:
        coords = " ".join(
            f"{x(t):.1f},{base - value * scale:.1f}" for t, value in values if start <= t <= end
        )
        return f'<polyline points="{coords}" stroke="{color}" stroke-width="2" fill="none"/>'

    graph: list[str] = []
    rows: list[str] = []
    for segment in receipt.segments:
        left = x(segment.start_ms)
        width = x(segment.end_ms) - left
        name = LABELS[segment.phase]
        fill = "#fff0dc" if segment.phase in ("freeze", "blackout") else "#ebf5f5"
        if segment.issues:
            fill = "#ffe8e7"
        graph.append(
            f'<rect x="{left}" y="4" width="{width - 1}" height="296" fill="{fill}"/><text x="{left + width / 2}" y="26" text-anchor="middle">{name}</text>'
        )
        changes = "—" if segment.reaction_ms is None else f"{segment.reaction_ms} ms"
        status = escape(", ".join(segment.issues)) or "通过"
        rows.append(
            f"<tr><th>{name}</th><td>{segment.raw}</td><td>{segment.delivered}</td><td>{segment.headers}</td><td>{changes}</td><td>{abs(segment.travel_m) * 1000:.1f} mm</td><td>{status}</td></tr>"
        )
    for t in range(start, end, 1000):
        graph.append(
            f'<path d="M{x(t)} 36 V300" stroke="#d9e1e6"/><text x="{x(t)}" y="321" text-anchor="middle">{(t - start) // 1000}s</text>'
        )
    graph.extend(
        [
            line([(t, v) for t, v, _ in trace.upstream], 145, 270, "#bd7218"),
            line([(t, v) for t, v, _ in trace.output], 145, 270, "#126392"),
            line([(t, pos[0]) for t, pos in trace.truth], 290, 52, "#007767"),
        ]
    )
    passed = receipt.status == "passed"
    result = "通过" if passed else "未通过"
    accent = "#006e61" if passed else "#aa302a"
    links = (
        '<footer><a href="plan.json">实验计划</a><a href="capture/mission.mcap">原始 MCAP</a><a href="capture/nav2.yaml">Nav2 参数</a><a href="capture/environment.json">环境与指纹</a><a href="receipt.json">验收回执</a></footer>'
        if local_links
        else ""
    )
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>导航复现 · Nav2 Triage</title>
<style>
*{{box-sizing:border-box}}body{{margin:auto;max-width:1140px;padding:4vw 20px;background:#f1f4f8;color:#172d42;font:15px/1.6 system-ui,'Microsoft YaHei',sans-serif;font-variant-numeric:tabular-nums}}
header,footer,.facts{{display:flex;gap:20px;flex-wrap:wrap;align-items:center;justify-content:space-between}}
h1{{margin:0;font-size:clamp(22px,3vw,32px)}}small,p,footer{{color:#52667a}}small{{letter-spacing:1px}}
strong{{color:{accent};font-size:22px}}section{{margin:20px 0;background:white;border:1px solid #dae4ee;border-radius:12px;padding:22px;overflow:auto}}
svg,table{{width:100%;min-width:770px}}text{{font-size:13px;fill:#394f63}}table{{border-collapse:collapse}}td,th{{text-align:right;padding:10px;border-bottom:1px solid #dde4ec}}th:first-child{{text-align:left}}
a{{color:#126392}}p{{margin:10px 0 0;font-size:14px}}b{{font-size:17px}}
</style><header><div><small>NAV2 TRIAGE　 /　 JAZZY · GAZEBO HARMONIC</small><h1>走廊导航 · 激光扫描时效复现</h1></div><strong>仿真验收　{result}</strong></header>
<section class="facts"><b>阈值 {timeout_ms} ms</b><b>目标 2.00 m</b><b>终点偏差 {receipt.goal_error_m * 100:.1f} cm</b><b>规划路径 {receipt.paths} 条</b><b>动作状态 {receipt.result}</b>{escape(" / ".join(receipt.issues))}</section>
<section><div style="margin-bottom:12px"><b style="color:#bd7218">━ 上游请求</b>　　 <b style="color:#126392">━ 输出速度</b>　　 <b style="color:#007767">━ 世界坐标 X</b></div>
<svg role="img" aria-label="速度与世界坐标随仿真时间的变化" viewBox="0 0 1020 334">
{"".join(graph)}<path stroke="#a7b4c1" d="M64 145H1000 M64 290H1000"/>
<text x="6" y="59">0.32</text><text x="6" y="146">0 m/s</text><text x="6" y="190">2 m</text><text x="6" y="292">0 m</text></svg>
<p>横轴从首次前进指令开始计时。橙色区域分别冻结扫描时间戳、暂停向监测器转发扫描。灰白尾段用于检查到达目标后的静止状态。</p></section>
<section><table><thead><tr><th>阶段</th><th>原始帧</th><th>转发帧</th><th>不同时间戳</th><th>状态切换</th><th>稳态纵向位移</th><th>检查</th></tr></thead><tbody>{"".join(rows)}</tbody></table>
<p>切换时间从阶段开始算起。位移取自 Gazebo 世界坐标。故障阶段跳过前 {timeout_ms + 350} ms。行驶阶段跳过前 400 ms。独立检查轮式里程计和输出命令。仅验证本次差速模型。无法据此确认实车根因或制动性能。</p></section>
{parameter_section(trace, receipt)}{links}</html>"""

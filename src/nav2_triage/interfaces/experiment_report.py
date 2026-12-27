"""Offline view of the verified timing model, with no executable content."""

from html import escape
from pathlib import Path

from nav2_triage.application.experiments.comparison import TimingComparison
from nav2_triage.application.experiments.contracts import Experiment, TimingInput
from nav2_triage.application.experiments.feedback import HypothesisReview, analyze
from nav2_triage.application.experiments.patterns import TimingGroup
from nav2_triage.application.ports import InputError


def render_plot(job: Experiment, data: TimingInput) -> str:
    result = job.result
    if not result or not result.matches(data):
        raise InputError("missing_result", "A verified completed experiment is required")
    step = data.tick_ms * 1_000_000
    start = int(data.window.start_ns)
    ceiling = max(int(result.max_age_ns), int(data.timeout_ns)) * 1.10

    def x(index: int) -> float:
        return 72 + 824 * index / max(1, result.ticks - 1)

    def y(ns: int) -> float:
        return 265 - 230 * ns / ceiling

    # Retain endpoints of each linear segment, including jumps at arrivals.
    paths: list[list[str]] = [[], []]
    cursor = 0
    for index in range(result.ticks):
        tick = start + index * step
        previous = cursor
        while cursor + 1 < len(data.scans) and int(data.scans[cursor + 1][0]) <= tick:
            cursor += 1
        if (
            index
            and previous == cursor
            and index != result.ticks - 1
            and (cursor + 1 == len(data.scans) or int(data.scans[cursor + 1][0]) > tick + step)
        ):
            continue
        for points, stamp in zip(paths, data.scans[cursor], strict=True):
            points.append(f"{x(index):.2f},{y(tick - int(stamp)):.2f}")
    grid: list[str] = []
    for i in range(5):
        value = round(ceiling * i / 4)
        row = y(value)
        grid.append(
            f'<path class="grid" d="M72 {row} H896"/><text x="62" y="{row + 4}" text-anchor="end">{value / 1e6:.3g}</text>'
        )
    for i in sorted({round((result.ticks - 1) * j / 4) for j in range(5)}):
        grid.append(f'<text x="{x(i)}" y="288" text-anchor="middle">{i * data.tick_ms}</text>')
    threshold = y(int(data.timeout_ns))
    marker = ""
    if result.first_stale_ns:
        offset = int(result.first_stale_ns) - start
        marker = f'<path stroke="#ab482c" stroke-dasharray="3 4" d="M{x(offset // step)} 28 V265"/>'
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 940 318" role="img" aria-label="扫描时效与阈值对比 · 单位毫秒">
<style>text{{fill:#445e70;font:13px system-ui}}.grid{{stroke:#dce5ea}}polyline{{stroke-width:2.6;stroke-linecap:round;fill:none}}</style>
<text x="72" y="16">毫秒</text>{"".join(grid)}{marker}
<path stroke="#ab482c" stroke-dasharray="7 4" d="M72 {threshold} H896"/>
<polyline stroke="#245bbe" points="{" ".join(paths[1])}"/><polyline stroke="#008570" points="{" ".join(paths[0])}"/>
<text x="480" y="312" text-anchor="middle">距事件窗口起点 / 毫秒</text></svg>"""


# Chinese report copy uses full-width punctuation.
# ruff: noqa: RUF001
def render_timing_controls(
    samples: list[tuple[list[tuple[int, int]], tuple[TimingGroup, ...]]],
) -> str:
    """Fixed seven-point synthetic demo, separate from the approved experiment."""
    sections: list[str] = []
    for index, (pairs, groups) in enumerate(samples, start=1):
        points = "　".join(f"({a}, {h})" for a, h in pairs)
        sections.append(
            f"<article><h2>0{index}　超时 4 / 7</h2><p>输入（到达时间 / 消息时间）　{points}</p>{render_groups(groups)}</article>"
        )
    page = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>扫描时序对照 · Nav2 Triage</title><style>
body{background:#eef4f7;color:#153549;font:15px/1.6 system-ui;margin:auto;max-width:960px;padding:24px}
header,article{background:white;padding:20px 26px;margin-bottom:16px;border-radius:12px}
header{background:#14384e;color:white}h1,h2,p,ul{margin:6px 0}h1{font-size:24px}h2{font-size:17px;color:#026860}
figure{overflow:auto;margin:16px 0}table{width:100%;min-width:630px;border-collapse:collapse}
th,td{padding:9px;text-align:right;border-bottom:1px solid #dce5ea}th:first-child{text-align:left}
thead{background:#eff4f7}td{font-variant-numeric:tabular-nums}
</style><header>NAV2 TRIAGE　/　合成时序对照
<h1>同样的超时次数，四种不同的记录</h1>
<p>检查点从 100 到 160 ms，步长 10 ms。消息年龄严格超过 20 ms 时计为超时。四组均从 130 ms 开始超时。</p>
<p>独立数值样例。数据未写入工单，不作为现场验收依据。</p></header>"""
    return page + "".join(sections) + "</html>"


def _milliseconds(ns: str) -> str:
    whole, fraction = divmod(int(ns), 1_000_000)
    return f"{whole}.{fraction:06d}".rstrip("0").rstrip(".")


def render_groups(groups: tuple[TimingGroup, ...]) -> str:
    labels = {
        "repeated_header": ("时间戳重复", "核对源端采样与转发记录。"),
        "late_on_arrival": ("到达时已超时", "时间戳仍在推进。核对时钟、积压与链路延迟。"),
        "arrival_gap": ("录制到达中断", "核对发布端、订阅端与录制完整性。"),
        "clock_regression": ("时间戳回退", "先检查时钟与乱序消息。"),
        "unresolved": ("证据不足", "缺少前序消息或到达后才过期。请核对历史和发布周期。"),
    }
    if not groups:
        return "<p>本窗口未复现超时。请核对采样步长与事件范围。</p>"
    rows: list[str] = []
    for g in groups:
        w = g.first
        label = labels[g.pattern][0]
        rows.append(
            f'<tr><th scope="row">{label}</th><td>{g.ticks} / {g.runs}</td>'
            f"<td>+{_milliseconds(w.offset_ns)}</td><td>{_milliseconds(w.age_at_arrival_ns)}</td>"
            f"<td>{_milliseconds(w.since_arrival_ns)}</td><td>{_milliseconds(w.age_ns)}</td></tr>"
        )
    hints = "".join(f"<li>{labels[g.pattern][0]}　{labels[g.pattern][1]}</li>" for g in groups)
    return f"""<figure><table class="patterns"><thead><tr><th>现象</th><th>检查点 / 段</th>
<th>首次出现</th><th>到达时年龄</th><th>距上次到达</th><th>检查时年龄</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></figure>
<p>单位为毫秒。每类取首个检查点，从窗口起点计算偏移。连续段数不等于故障次数。</p>
<ul>{hints}</ul>"""


def _controls(value: TimingComparison) -> str:
    labels = {
        "not_reproduced": "原记录未复现超时，请复核窗口和步长。",
        "no_repeat": "没有连续重复的时间戳，请检查传输延迟和到达间隔。",
        "short_window": "窗口太短，断流对照未覆盖超时。请扩大时间窗。",
        "clock_regression": "原始或推演时间戳发生回退，请先核对时钟与乱序消息。",
        "unchanged": "调整后超时数不变，请检查其他延迟来源。",
        "partial": "调整后仍有超时，请对照到达间隔继续核查。",
        "cleared": "调整后本窗口内的超时全部消失。建议核对源端时间戳与转发记录。",
    }
    rows = "".join(
        f'<tr><th scope="row">{label}</th><td>{row.stale_ticks} / {row.ticks}</td>'
        f"<td>{row.arrival_gap_ticks}</td><td>{int(row.max_age_ns) / 1e6:.6g} ms</td></tr>"
        for label, row in (
            ("原始记录", value.baseline),
            ("调整重复时间戳", value.candidate),
            ("正常对照", value.normal),
            ("断流对照", value.blackout),
        )
    )
    return f"""<h2>重复时间戳会影响超时判定吗？</h2>
<p>在副本中调整 {value.repeated_scans} 条连续重复记录，保留每段首条消息的到达延迟。到达时刻和阈值不变。</p>
<figure><table><thead><tr><th>输入</th><th>超时检查点</th><th>其中到达也超时</th><th>最大年龄</th></tr></thead>
<tbody>{rows}</tbody></table></figure>
<p><b>减少 {value.removed_ticks} 个超时检查点</b>　{labels[value.finding]}</p>
<p>正常对照在每个检查点提供新消息，断流对照仅在起点提供一条。两组均为合成输入。推演不能证明实车修复有效。</p>
<details><summary>对照方法与副本摘要</summary>{value.schema_version}　{value.candidate_sha256}</details>"""


def _feedback(value: HypothesisReview) -> str:
    status = {
        "supported": "支持",
        "partial": "部分支持",
        "insufficient": "证据不足",
        "conflict": "冲突",
    }
    reasons = {
        "no_anchor": "本计划未绑定可核验的监控事件，无法将窗口结果对应到原调查。",
        "uncertain_observation": "原调查无法确认事件时的扫描时效。",
        "missing_history": "事件前缺少可比的相邻扫描。",
        "clock_regression": "原始或推演时间戳出现回退。",
        "event_fresh": "原调查显示事件时扫描仍然有效。",
        "header_advanced": "事件前最后一条消息时间戳已推进，调整其他重复记录不会改变此时的年龄。",
        "unverified_control": "窗口太短，断流对照未触发超时。",
        "grid_missed_event": "事件前的检查点未捕获对应扫描的超时。",
        "residual_timeout": "调整后消息年龄降低，但仍超时。",
        "near_threshold": "调整后的年龄落入时间对齐误差范围。",
        "mixed_window": "事件时超时消失，但窗口中仍有其他异常或剩余超时。",
        "repeat_cleared": "调整后事件时的扫描恢复有效，窗口超时全部消失，断流对照仍触发超时。",
    }
    actions = {
        "collect_monitor_scan": "补采监控事件和前序扫描。",
        "check_clock": "检查时钟同步、乱序和消息转发。",
        "check_other_sources": "复核坐标变换和其他启用的观测源。",
        "check_transport": "核对源端采样时间、队列积压和传输记录。",
        "extend_window": "扩大事件窗口以覆盖断流超时。",
        "check_sampling": "复核采样步长和时钟对齐误差。",
        "review_original": "对照原始扫描和监控记录，人工复核其他观测源与坐标变换。",
    }
    detail = refs = ""
    a = value.anchor
    if a and value.offset_ns is not None and value.adjusted_age_ns is not None:
        prior = {"stale": "超时", "fresh": "有效", "uncertain": "未确认"}[a.scan_state]
        detail = f"""<p>原调查　扫描{prior} · 监控事件 +{_milliseconds(value.offset_ns)} ms</p>
<p>消息年龄　{_milliseconds(a.observed_age_ns)} ms → {_milliseconds(value.adjusted_age_ns)} ms　阈值 {_milliseconds(value.timeout_ns)} ms · 对齐容差 {_milliseconds(a.alignment_ns)} ms</p>"""
        refs = f"监控　{a.monitor_id}<br>事件前扫描　{a.scan_id}<br>上一条扫描　{a.previous_scan_id or '—'}<br>"
    origin = "原调查线索" if value.origin == "investigation_lead" else "实验追加假设"
    return f"""<h2>假设复核 · {status[value.assessment]}</h2>
<p>{origin}　重复时间戳能否解释监控事件时的扫描超时？</p>{detail}
<p>{reasons[value.reason]}</p><p><b>建议</b>　{actions[value.next_check]}</p>
<p>仅复核录制时间模型。实车根因未确认。保留原调查，等待人工复核。</p>
<details><summary>证据引用与对照摘要</summary>{refs}时效对照　{value.comparison_sha256}<br>现象分解　{value.patterns_sha256}</details>"""


def render_experiment(job: Experiment, data: TimingInput) -> str:
    plot = render_plot(job, data)
    analysis = analyze(job, data)
    result = job.result
    assert result
    start = int(data.window.start_ns)
    first = (
        f"+{(int(result.first_stale_ns) - start) // 1_000_000} ms"
        if result.first_stale_ns
        else "未超时"
    )
    plan = job.plan
    guard = plan.engine.sandbox
    limits = (
        f"{guard.backend} · {guard.memory_mib} MiB · CPU {guard.cpu_seconds} s · 墙钟 {plan.engine.wall_ms} ms"
        if guard
        else "历史回执未记录系统限额"
    )
    finding = "未观测到超时。"
    if result.stale_ticks:
        finding = f"有 {result.recent_arrival_stale_ticks} 个超时检查点仍有近期到达的消息。另有 {result.arrival_gap_ticks} 个检查点距上次录制到达也已超过阈值。"
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>扫描时效实验 · Nav2 Triage</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#eff4f7;color:#152f42;font:15px/1.65 system-ui}}
main{{max-width:1040px;margin:auto;padding:32px 4%}}header,article,section div{{border-radius:12px;padding:20px 24px;background:white}}
header{{color:white;background:#123449}}header b{{color:#76e0cc;letter-spacing:1px}}h1,h2,p{{margin:5px 0}}h2{{font-size:19px}}
section{{display:grid;grid-template-columns:repeat(auto-fit,minmax(175px,1fr));gap:12px;margin:16px 0}}
section b{{display:block;font-size:22px}}svg{{display:block;width:100%;min-width:560px}}figure{{margin:10px 0;overflow:auto}}text{{fill:#445e70;font-size:13px}}
.grid{{stroke:#dce5ea}}polyline{{stroke-width:2.6;stroke-linecap:round;fill:none}}details{{overflow-wrap:anywhere;color:#496174;margin-top:18px}}summary{{cursor:pointer}}
table{{width:100%;border-collapse:collapse;min-width:490px;font-variant-numeric:tabular-nums}}
th,td{{text-align:right;padding:9px;border-bottom:1px solid #dce5ea}}th:first-child{{text-align:left}}
thead{{background:#eff4f7}}table:not(.patterns) tbody tr:nth-child(2){{background:#e6f7f5;color:#05615b}}
</style><main><header><b>NAV2 TRIAGE　/　离线时间模型</b>
<h1>扫描消息时效检查</h1>工单 NT-{plan.request.case_id[:8].upper()} · v{plan.request.version}　/　{plan.scan_count} 条扫描 · 步长 {data.tick_ms} ms</header>
<section><div>超时检查点<b>{result.stale_ticks} / {result.ticks}</b></div><div>首次超时 · 窗口内<b>{first}</b></div>
<div>最大消息年龄<b>{int(result.max_age_ns) / 1e6:.6g} ms</b></div><div>超时阈值<b>{int(data.timeout_ns) / 1e6:.6g} ms</b></div></section>
<article>{_feedback(analysis.feedback)}
<hr style="border:0;border-top:1px solid #dce5ea;margin:20px 0">
<h2>消息年龄与到达间隔</h2><p>{finding}</p>
<p><b style="color:#245bbe">━ 距消息时间戳</b>　<b style="color:#008570">━ 距录制到达</b>　<b style="color:#ab482c">┄ 超时阈值</b></p>
<figure>{plot}</figure>
<p>按录制时间计算。严格超过阈值时计入超时。折线连接离散检查点。此实验不能证明传感器故障、控制器行为或实车停车原因。</p>
<hr style="border:0;border-top:1px solid #dce5ea;margin:20px 0">
<h2>超时现象分解</h2>
{render_groups(analysis.profile.groups)}
<p>仅凭录制侧时序无法认定传输故障或硬件停机。</p>
<hr style="border:0;border-top:1px solid #dce5ea;margin:20px 0">
{_controls(analysis.comparison)}
<hr style="border:0;border-top:1px solid #dce5ea;margin:20px 0">
<h2>执行环境</h2><p>{limits}</p>
<p>操作端派发 · Agent 只读 · 未启用系统级网络隔离</p>
<details><summary>查看执行记录与输入摘要</summary>
实验　{job.experiment_id}<br>调查　{plan.request.run_id}<br>执行器　{plan.engine.name} · Python {escape(plan.engine.python)}<br>
窗口起点　{start} ns<br>首次超时　{result.first_stale_ns or "—"} ns<br>计划　{job.plan_sha256}<br>录制　{plan.recording_sha256}<br>执行器摘要　{plan.engine.worker_sha256}<br>解释器摘要　{guard.interpreter_sha256 if guard else "—"}<br>调度程序摘要　{guard.supervisor_sha256 if guard else "—"}</details></article></main></html>"""


def save_experiment(path: Path, job: Experiment, data: TimingInput) -> None:
    if path.suffix.lower() != ".html":
        raise InputError("invalid_output", "Choose a new HTML file")
    html = render_experiment(job, data)
    try:
        with path.open("x", encoding="utf-8") as stream:
            stream.write(html)
    except FileExistsError as exc:
        raise InputError("output_exists", "Refusing to overwrite an existing report") from exc

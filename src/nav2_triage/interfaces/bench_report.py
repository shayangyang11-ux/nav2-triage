"""Offline, script-free report for native simulation results."""

from html import escape

from nav2_triage.application.experiments.bench import BenchReceipt
from nav2_triage.application.experiments.patch_regression import PatchTrial
from nav2_triage.application.experiments.simulation import SimulationPlan, SimulationReview


def render(
    plan: SimulationPlan,
    report: SimulationReview,
    receipt: BenchReceipt,
    *,
    patch: PatchTrial | None = None,
) -> str:
    sections: list[str] = []
    repair = any(t.arm == "obstacle" for t in plan.trials)
    width = 6 if repair else 4
    title = "扫描适配器修复验证" if repair else "扫描时效与停车响应"
    extra = ""
    note = "仅调整副本中的重复时间戳。"
    if repair:
        extra = '<a href="adapter.diff">代码差异</a>　<a href="stimuli.json">适配器输入</a>　'
        note = "前两组使用相同的合成采集时间与批次。旧版复现停车才符合预期。后四组使用修正版。"
    if patch:
        title = "已审核补丁 · 隔离回归" if patch.approval else "合成示例 · 扫描发布节点回归"
        extra = '<a href="regression.json">回归记录</a>　' + extra
        note = "前两组将相同的合成扫描经 ROS 2 送入两个版本的发布节点。其余四组使用候选版本。"
        identity = (
            ("审核 ID　" + patch.approval.review_id)
            if patch.approval
            else "独立合成实验　·　不代表任何工作区已获批准"
        )
        sections.append(f"""<section><h2>发布节点与输入范围</h2>
        <p>{identity}</p><p>{note}</p><p>第一组仅使用重复段的时间锚点。第二组增加接近超时边界的非均匀输入。采集时间按首次延迟推算。</p>
        <footer>基线 SHA-256　{patch.before_sha256}<br>候选 SHA-256　{patch.after_sha256}</footer></section>""")
    labels = {
        "original": "旧版 · 复现停车" if repair else "原始时序",
        "candidate": "新版 · 恢复前进" if repair else "调整副本",
        "normal": "正常供数",
        "blackout": "断流保护",
        "delayed": "过期帧保护",
        "obstacle": "障碍物保护",
    }
    states = {
        "passed": "符合",
        "regression": "回归失败",
        "not_reproduced": "未复现",
        "infra_error": "环境异常",
    }
    for start in range(0, len(plan.trials), width):
        trial = plan.trials[start]
        timeout = int(trial.timing.timeout_ns) / 1e6
        maximum = max(
            [timeout]
            + [
                int(p.age_ns) / 1e6
                for row in report.observations[start : start + width]
                for p in row.probes
            ]
        )
        rows: list[str] = []
        for i in range(start, start + width):
            row = report.observations[i]
            ages = [int(p.age_ns) / 1e6 for p in row.probes]
            bars = "".join(
                f'<div class="track"><span style="width:{age / maximum * 100:.3f}%;background:{"#cf7343" if age > timeout else "#138677"}"></span><i style="left:{timeout / maximum * 100:.3f}%"></i></div>'
                for age in ages
            )
            actions = " / ".join(f"{p.output.linear_x_m_s:g}" for p in row.probes) or "—"
            age_text = " / ".join(f"{age:g}" for age in ages) or "—"
            rows.append(f"""<tr><td>{labels[row.arm]}<small>{row.arm}</small></td>
<td>{bars}<small>{age_text} ms</small></td><td>{actions}</td><td>{receipt.displacement_mm[i]:.2f}</td>
<td><b class="{row.status}">{states[row.status]}</b><small>{escape(row.reason)}</small></td>
<td><a href="captures/trial-{i}.mcap">MCAP</a> · <a href="captures/trial-{i}.json">运动</a> · <a href="captures/{i}.log">日志</a></td></tr>""")
        sections.append(f"""<section><h2>{escape(trial.case)}</h2><p>源超时阈值 {timeout:g} ms　·　位移观测窗口 {2 * trial.timing.tick_ms} ms</p>
<div class="scroll"><table><thead><tr><th>输入分组</th><th>两次扫描年龄 · 竖线为阈值</th><th>输出速度 (m/s)</th><th>位移 (mm)</th><th>复核</th><th>原始记录</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></div></section>""")
    count = sum(o.status == "passed" for o in report.observations)
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>{title} · Nav2 Triage</title><style>
body{{margin:0;background:#edf3f6;color:#173449;font:15px/1.6 system-ui,sans-serif;font-variant-numeric:tabular-nums}}
main{{max-width:1100px;margin:28px auto;padding:0 16px}}header,section{{border-radius:16px;background:white;padding:24px;margin:16px 0}}
header{{background:#112f42;color:white}}aside{{float:right;font-size:28px;text-align:right}}
h1,h2,p{{margin:4px 0}}h1{{font-size:26px}}h2{{font-size:18px}}small,th,p,footer{{color:#506b7b}}small{{display:block}}
aside small{{color:#9fe7d7}}a{{color:#006d70;text-decoration:underline;text-underline-offset:4px}}
table{{border-collapse:collapse;width:100%;white-space:nowrap}}.scroll{{overflow:auto}}td,th{{padding:13px 10px;border-bottom:1px solid #e2eaef;text-align:left}}
th{{font-size:13px}}td:nth-child(2){{width:25%}}.track{{height:6px;margin:6px 0;background:#e7edf0;position:relative}}
span,i{{display:block;height:100%}}i{{position:absolute;top:-2px;width:2px;height:10px;background:#283f51}}
b{{border-radius:6px;padding:3px 7px;background:#ffe8da;color:#913a15}}.passed{{background:#dbf4eb;color:#126451}}
footer{{overflow-wrap:anywhere}}@media(max-width:600px){{aside{{float:none;text-align:left}}header,section{{padding:14px}}}}
</style><main><header><aside>{count} / {len(plan.trials)}<small>{states[receipt.status]}</small></aside>NAV2 TRIAGE　/　JAZZY
<h1>{title}</h1>Nav2 Collision Monitor {escape(report.nav2)}　·　Gazebo Sim {escape(report.simulator)}</header>
<nav>{extra}<a href="review.html">逐点复核</a>　<a href="plan.json">实验计划</a>　<a href="captures/environment.json">运行环境</a>　<a href="receipt.json">验收回执</a></nav>
{"".join(sections)}<footer>使用受控扫描输入和单刚体速度模型。采样点按时间先后排列。{note}未修改 Nav2 源码。位移不代表车辆制动距离。<br>
计划 SHA-256　{report.plan_sha256}</footer></main></html>"""

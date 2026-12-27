"""Self-contained and script-free comparison view."""

from html import escape

from nav2_triage.application.experiments.planner_evaluation import Comparison, Score

LABEL = {
    "test_stamp": "时间戳冻结",
    "test_delivery": "传输中断",
    "collect_headers": "核对时间戳",
    "collect_transport": "补采收发记录",
    "inspect_motion": "检查运动",
    "inspect_sources": "复核其他来源",
    "repeat_build": "统一环境复测",
    "completed": "完成",
    "needs_evidence": "请求补证",
    "failed": "失败",
    "uncovered": "缺少录制",
    "consistent": "响应一致",
    "conflict": "响应冲突",
    "inconclusive": "证据不足",
}


def match_label(value: bool | None) -> str:
    return "—" if value is None else ("符合" if value else "偏离")


def row(score: Score) -> str:
    steps: list[str] = []
    for event in score.steps:
        if event.selection:
            choice = event.selection.choice
            title = LABEL[choice] if choice in LABEL else f"对照 {score.proposed_ms[-1]} ms"
            detail = f"引用 {' / '.join(map(str, event.selection.references))}"
        else:
            title = escape(event.issue or "未决")
            detail = "已停止"
        steps.append(f"<td>{title}<small>{detail} · {event.elapsed_ms} ms</small></td>")
    cost = (
        f"¥ {score.estimated_microcny / 1e6:.6f}"
        if score.estimated_microcny is not None
        else "计量不完整"
    )
    tokens = (
        f"{score.input_tokens} / {score.output_tokens}" if score.input_tokens is not None else "—"
    )
    n = score.replayed_rounds
    failures = f"{score.regression_rounds}/{n}" if n else "—"
    return f"""<tr><th>{escape(score.spec.model)}<small>{LABEL[score.outcome]}</small></th>
    {"".join(steps)}{"<td>—</td>" * (3 - len(steps))}
    <td>{match_label(score.hypothesis_match)} / {match_label(score.followup_match)}
    <small>无效动作 {score.invalid_decisions}/{len(score.steps)}</small></td>
    <td>{score.elapsed_ms} ms<small>{tokens} token</small></td>
    <td>{cost}<small>未计量预留 ¥ {score.unmetered_reserve_microcny / 1e6:.6f}</small></td>
    <td>{failures}<small>复用 {score.replayed_segment_ms / 1000:.2f} s</small></td></tr>"""


def render(report: Comparison) -> str:
    finding = report.finding
    a, b = report.recorded_ms
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>导航实验 · 规划策略对照</title>
<style>
body{{margin:5vw auto;width:92%;max-width:1360px;background:#f2f5f8;color:#18304a;
font:15px/1.7 system-ui,sans-serif;font-variant-numeric:tabular-nums}}
header{{color:#c0d5ed;background:#102941;padding:26px 32px;border-radius:14px}}
b{{color:#66e0cf;letter-spacing:2px}}h1{{color:white;margin:.3em 0;font-size:28px}}
section{{overflow:auto;background:white;border:1px solid #dce3ea;border-radius:14px;margin:22px 0}}
table{{border-collapse:collapse;width:100%;white-space:nowrap}}
th,td{{padding:18px 13px;text-align:left;border-bottom:1px solid #e6edf2}}
thead,small,p{{font-size:13px;color:#51677f}}small{{display:block;margin-top:5px}}
tbody th{{color:#006d64}}code{{overflow-wrap:anywhere}}p{{margin:6px 0}}
</style><header><b>NAV2 TRIAGE　 /　 REPLAY</b><h1>导航实验 · 规划策略对照</h1>
差速走廊　 A {a} ms → B {b} ms　 ·　 {LABEL[finding.assessment]}　 ·　 新增仿真 0 轮</header>
<section><table><thead><tr><th>策略 / 状态</th><th>01 假设</th><th>02 对照</th><th>03 复核</th>
<th>假设 / 复核匹配</th><th>耗时 / 输入输出</th><th>估算费用</th><th>回归轮次 / 复用轮次</th>
</tr></thead><tbody>{"".join(row(s) for s in report.results)}</tbody></table></section>
<p>复核导航曲线与参数来源　<a href="round-1.html">A 轮 · {a} ms</a>　　 <a href="round-2.html">B 轮 · {b} ms</a></p>
<strong>解读范围</strong>
<p>每种策略仅评估一条轨迹。匹配依据为重复时间戳复核与独立仿真建议。完成代表走完三步。不能据此判断实车根因或模型总体准确率。</p>
<p>复用时长为已读仿真片段之和。回归轮次表示录制未通过任务判据。缺少对应阈值时停止。费用按项目费率估算。</p>
<p>核查每步观测、引用和计量请查看同目录 comparison.json。工单快照 SHA-256　<code>{escape(report.campaign_sha256)}</code></p>
</html>"""

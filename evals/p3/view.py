"""Static review of selected checks and their false positives."""

# ruff: noqa: RUF001
from html import escape

from scripts.costmap_bench.protocol import REPEATS
from scripts.costmap_bench.view import STYLE, mark

LABELS = {
    "upstream_projection": "上游检查项映射",
    "enhanced": "增强规则",
    "general": "通用编程提示",
    "investigator": "受限调查提示",
}
NAMES = {"before": "旧版", "after": "上游修复", "grid_only": "只修显示", "full_only": "始终全量"}
NOTES = {
    "single_order": "缺少另一种订阅顺序。",
    "update_before_edit": "首次发布就要求增量，此时还没有改动栅格。",
    "no_edit_checks": "没有检查单格改动后的输出。",
}


def render(plans, report):
    rows = []
    details = []
    for key, label in LABELS.items():
        if key not in plans:
            continue
        plan = plans[key]
        score = report["policies"][key]
        if not plan["runs"]:
            rows.append(f"<tr><td>{label}</td><td colspan=5>无有效方案</td></tr>")
            continue
        counts = score["rejected_repeats"]
        cells = []
        for arm in NAMES:
            ok = counts[arm] == (0 if arm == "after" else REPEATS)
            cells.append(f"<td>{mark(str(counts[arm]) + ' / ' + str(REPEATS), ok)}</td>")
        state = mark("通过" if score["passed"] else "未通过", score["passed"])
        rows.append(f"<tr><td>{label}</td>{''.join(cells)}<td>{state}</td></tr>")
        steps = []
        for ops in plan["runs"]:
            steps.append("<li><code>" + escape(" → ".join(ops)) + "</code></li>")
        failures = []
        for arm, name in NAMES.items():
            for item in score["failures"][arm]:
                mode = "提前" if item["mode"] == "early" else "迟到"
                prefix = "expect_" if item["present"] else "absent_"
                failures.append(
                    f"<tr><td>{name}</td><td>{mode}</td><td>{item['phase']}</td>"
                    f"<td>{prefix}{item['channel']}</td><td>{item['count']}</td></tr>"
                )
        cost = plan.get("usage")
        usage = f" · 估算 ¥{cost['cost_microcny'] / 1000000:.6f}" if cost else ""
        reads = escape(" → ".join(plan["reads"])) or "无"
        notes = "".join(NOTES[n] for n in score["audit"])
        details.append(f"""<details><summary>{label}　·　{score["assertions"]} 项断言　·
        {int(plan["calls"])} 次模型请求{usage}</summary><article>读取顺序　{reads}
        <p>{notes}</p>
        <ol>{"".join(steps)}</ol>
        <table><thead><tr><th>被拒实现</th><th>订阅</th><th>阶段</th><th>失败断言</th>
        <th>次数</th></tr></thead><tbody>{"".join(failures)}</tbody></table></article></details>""")
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>K7 · 实验设计对照</title><style>{STYLE} article{{padding:0 18px 20px}}
code{{overflow-wrap:anywhere}}li{{margin:12px 0}}</style><main>
<header><small>NAV2 TRIAGE　 /　 P3-C　 /　 K7</small><h1>哪些实验能区分正确和错误的修复？</h1>
对同一工单的冻结方案逐条回放　·　每种实现 {REPEATS} 轮　·　不累计为独立工单</header>
<h2>各实验拒绝该实现的轮数</h2><p>旧版和两种错误修复应始终被拒。上游修复应始终被接受。
只要误拒一次上游修复，该方案的缺陷检出不计分。总验收还要求订阅顺序对照与迟到后的两路增量检查。</p>
<section><table><thead><tr><th>实验来源</th>{"".join("<th>" + name + "</th>" for name in NAMES.values())}
<th>总验收</th></tr></thead><tbody>{"".join(rows)}</tbody></table></section>
<h2>查看断言与失败位置</h2><p>initial 是首次发布，delta 是单格改动，resize 是尺寸改变。
早到与迟到均可触发一次失败，同轮任一断言失败即拒绝该实现。上游一行仅映射已有检查项。</p>
{"".join(details)}
<footer>方案摘要　{report["design_sha256"]}<br>采集摘要　{report["capture"]}</footer></main></html>"""

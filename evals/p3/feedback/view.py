"""No-script review of paired diagnosis and revision history."""

# ruff: noqa: RUF001
from html import escape

from scripts.costmap_bench.view import STYLE, mark

from .evidence import seeds

LABELS = {"general": "通用编程", "investigator": "受限调查"}
HEADS = {"retry": "仅复审", "feedback": "执行反馈"}
CRITERIA = {
    "detects_original": "检出旧版",
    "accepts_fix": "接受正确修复",
    "rejects_partial": "拦截只修显示",
    "rejects_full": "拦截始终全量",
    "isolates_order": "控制订阅顺序",
    "checks_incremental": "验证迟到增量",
}


def status(ok):
    return mark("通过" if ok else "未通过", ok)


def names(ids):
    return escape("、".join(ids) or "无")


def show_ops(runs):
    if not runs:
        return "未提交有效指令"
    return (
        "<ol>"
        + "".join("<li><code>" + escape(" → ".join(seq)) + "</code></li>" for seq in runs)
        + "</ol>"
    )


def notes(data):
    if data is None:
        return "本轮未提供观测"
    items = []
    for index, windows in enumerate(data, 1):
        line = "　".join(f"{phase} {counts}" for phase, counts in windows.items())
        items.append(f"运行 {index}　{escape(line)}")
    return "<br>".join(items)


def detail(label, attempts, turns, initial):
    parts = [f"<details><summary>{label}</summary><article><b>初始方案</b>{show_ops(initial)}"]
    for n, (attempt, turn) in enumerate(zip(attempts, turns, strict=True), 1):
        s = attempt["score"]
        gaps = [v for k, v in CRITERIA.items() if not s.get("criteria", {}).get(k)]
        parts.append(f"""<h3>第 {n} 次修订　{status(s["passed"])}</h3>
        <p>{notes(turn["measurements"])}</p>
        <p>准确指出　{names(attempt["identified"])}<br>漏报　{names(attempt["missed"])}<br>
        误报　{names(attempt["false_flags"])}</p>
        {show_ops(turn["runs"])}<p>未满足的验收项　{names(gaps)}</p>""")
    parts.append("</article></details>")
    return "".join(parts)


def render(result, histories):
    rows = []
    secondary = []
    details = []
    original = seeds()
    for role, source in LABELS.items():
        for condition, title in HEADS.items():
            name = role + "_" + condition
            row = result["policies"][name]
            attempts = row["attempts"]
            label = f"{source} · {title}"
            cols = [status(a["score"]["passed"]) for a in attempts]
            cols.extend(["未执行"] * (2 - len(cols)))
            if attempts:
                first = attempts[0]
                found = len(first["identified"])
                flagged = (
                    f"{found}/{found + len(first['missed'])}，误报 {len(first['false_flags'])}"
                )
            else:
                flagged = "未执行"
            score = attempts[-1]["score"] if row["complete"] else {}
            counts = score.get("rejected_repeats")
            matrix = (
                " / ".join(str(counts[k]) for k in ("before", "after", "grid_only", "full_only"))
                if counts
                else "—"
            )
            rows.append(
                f"<tr><td>{label}</td><td>{flagged}</td><td>{cols[0]}</td><td>{cols[1]}</td><td>{matrix}</td></tr>"
            )
            details.append(detail(label, attempts, histories.get(name, []), original[role]))
            secondary.append((label, score))
    rules = result["rules"]
    secondary.append(("增强规则", rules))
    robustness = []
    for label, score in secondary:
        counts = score.get("synthetic")
        if counts is None:
            cells = '<td colspan="2">正确实现未通过或结果缺失</td>'
        else:
            cells = "".join(f"<td>{counts[k]} / 5</td>" for k in ("extra_full", "lost_resize"))
        robustness.append(f"<tr><td>{label}</td>{cells}</tr>")
    matrix = " / ".join(
        str(rules["rejected_repeats"][k]) for k in ("before", "after", "grid_only", "full_only")
    )
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>执行反馈对照 · K7</title><style>{STYLE}article{{padding:0 20px 14px}}
code{{overflow-wrap:anywhere}}summary{{font-weight:600}}th,td{{padding:12px}}</style>
<main><header><small>NAV2 TRIAGE　/　P3-D　/　K7</small><h1>执行反馈能帮助模型修正实验吗？</h1>
同一工单 · 两份初始方案 · {result["calls"]} 次请求 · 估算 ¥{result["cost_microcny"] / 1000000:.6f}</header>
<h2>两次修改机会，按末轮验收</h2>
<p>首轮定位按修订前的错误断言计数。拒绝轮数依次为旧版、正确修复、只修显示、始终全量。
目标为 5 / 0 / 5 / 5，同时要求有订阅顺序对照和迟到后的两路增量检查。</p>
<section><table><thead><tr><th>方案</th><th>首轮定位</th><th>第一轮</th><th>第二轮</th><th>末轮拒绝数</th></tr></thead>
<tbody>{"".join(rows)}<tr><td>增强规则</td><td>独立生成</td><td colspan="2">{status(rules["passed"])}</td>
<td>{matrix}</td></tr></tbody></table></section>
<h2>额外检查 · 合成干预</h2>
<p>只对接受正确修复的末轮方案检查。下表统计迟到订阅时拒绝异常的次数，不计入主验收。</p>
<section><table><thead><tr><th>方案</th><th>单格增量附带多余全图</th><th>改尺寸后缺失底图</th></tr></thead>
<tbody>{"".join(robustness)}</tbody></table></section>
<h2>回看输入与改动</h2><p>数组顺序为显示底图、原始底图、显示增量、原始增量。
反馈只来自修复前版本。漏报和误报由评分端事后核对，不反馈给模型。</p>
{"".join(details)}<footer>评分批次　{result["capture"]}<br>方案记录　{result["history"]}</footer></main></html>"""

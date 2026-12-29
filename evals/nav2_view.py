# ruff: noqa: RUF001  # Chinese report typography
"""Standalone engineering review with links back to pinned upstream code."""

import json
from html import escape

from evals.retention_view import STYLE

NAMES = {
    "search": "词项与比较符规则",
    "agent_search": "模型选文件 + 规则定位",
    "agent": "模型选文件 + 模型定位",
}
BASE = "https://github.com/ros-navigation/navigation2"
CSS = """
main{max-width:1160px}section{overflow-x:auto}table{border-collapse:collapse;width:100%}
th,td{border-bottom:1px solid #dce5ee;text-align:left;vertical-align:top;padding:12px 12px 12px 0}
th{color:#496478;font-weight:550;white-space:nowrap}td:first-child{min-width:150px}
td{font-variant-numeric:tabular-nums}h2{font-size:19px;margin:0 0 8px}
code,p{overflow-wrap:anywhere}aside{border-left:3px solid #096c63;background:#eff8f6;padding:10px 14px}
aside p{margin:4px 0}.miss{color:#a64c20}header{border-left:4px solid #096c63;padding-left:18px}
"""


def cite(case, path, line):
    if not path:
        return "未提交有效位置"
    root = case.get("source_prefix", "nav2_collision_monitor/")
    url = f"{BASE}/blob/{case['revision']}/{root}{path}#L{line}"
    return f'<a href="{escape(url, quote=True)}">{escape(path.rsplit("/", 1)[-1])} · L{line}</a>'


def section(case):
    rows = []
    for name, m in case["methods"].items():
        match = (
            "<strong>精确</strong>"
            if m["exact"]
            else "邻近"
            if m["nearby"]
            else "同文件"
            if m["correct_file"]
            else '<span class="miss">未命中</span>'
        )
        files = "<br>".join(escape(p.rsplit("/", 1)[-1]) for p in m["files"])
        rows.append(f"""<tr><td>{NAMES[name]}</td><td>{files}</td><td>{m["shown_lines"]}</td>
        <td>{cite(case, m["file"], m["line"])}<br><code>{escape(m["excerpt"] or "")}</code></td>
        <td>{match}</td></tr>""")
    proposal = case["proposal"]
    detail = ""
    if proposal:
        detail = f"""<aside><small>模型提出 · 待独立实验复核</small>
        <p>{escape(proposal["mechanism"])}</p><p><strong>验证建议</strong> {escape(proposal["probe"])}</p></aside>"""
    elif case["status"] is not None:
        detail = f"<p>模型步骤记录 {escape(' / '.join(case['status']) or '未运行')}</p>"
    truth = " · ".join(cite(case, case["target"], n) for n in case["anchors"])
    return f"""<section><small>{case["candidate_files"]} 份文件 · {case["candidate_lines"]:,} 行 · {case["revision"][:12]}</small>
    <h2>{escape(case["title"])}</h2><p lang="en">{escape(case["symptom"])}</p>
    <table><thead><tr><th>策略</th><th>选择文件</th><th>片段行数</th><th>提交位置</th><th>结果</th></tr></thead>
    <tbody>{"".join(rows)}</tbody></table>
    <p>修复前锚点　{truth}　<a href="{BASE}/commit/{case["fix"]}">核对上游改动 ↗</a></p>
    {detail}<p><strong>评分后独立复核 · 手写算例</strong> {escape(case["illustration"]["note"])}</p>
    <details><summary>查看数值对照（未执行上游代码）</summary>
    <pre>{escape(json.dumps(case["illustration"]["rows"], indent=2))}</pre></details></section>"""


def render(report):
    n = len(report["cases"])
    rows = []
    for name, metrics in report["summary"].items():
        scores = "".join(
            f"<td>{metrics[k]} / {n}</td>"
            for k in ("retrieved", "visible", "correct_file", "nearby", "exact")
        )
        rows.append(f"<tr><td>{NAMES[name]}</td>{scores}</tr>")
    cost = report["cost_microcny"] / 1e6
    meter = "已计量" if report["metering_complete"] else "用量不完整，仅已知部分"
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Nav2 Triage · 历史修复定位复核</title><style>{STYLE}{CSS}</style>
    <main><header><small>NAV2 TRIAGE　/　EA-018　/　历史修复回放</small>
    <h1>从故障症状定位上游代码</h1>Navigation2 · collision monitor　/　{n} 例　/　{report["requests"]} 次模型请求　/　{meter} ¥{cost:.6f}</header>
    <section><h2>选对文件之后，能否找对行？</h2><table>
    <thead><tr><th>方法</th><th>入选两文件</th><th>锚点可见</th><th>最终文件正确</th><th>±3 行内</th><th>精确</th></tr></thead>
    <tbody>{"".join(rows)}</tbody></table><p>只提供修复前的生产代码。精确按原行号计，纯插入以前一可执行行为锚点。
    片段行数指进入定位步骤的原始行数，不等同于人工耗时。</p></section>
    {"".join(section(c) for c in report["cases"])}
    <footer>症状由评测者改写。历史代码可能出现在训练数据中。仅衡量定位一致性，未运行上游程序或验证实车因果关系。外部链接指向 GitHub。</footer></main></html>""".encode()

"""Static paired evaluation dashboard with links to independent review sheets."""
# ruff: noqa: RUF001

from html import escape

from evals.edge_gate import KINDS, MODES
from evals.retention_view import STYLE

GROUPS = {"field": "实车", "lab": "实验室", "simulation": "仿真"}
NAMES = {"rules": "规则", "current": "当前模型", "candidate": "候选模型"}
TYPES = {"arrival_gap": "断流", "header_repeated": "冻结"}
VERDICT = {"uncertain": "待核实", "pending": "待标注", "clean": "确认正常", "events": "已标注"}
REASONS = {
    "paired_regression": "存在逐案退化",
    "unresolved_field": "实车样本待核实或质量受限",
    "field_error": "候选模型在实车上有漏报或误报",
    "insufficient_field_devices": "满足覆盖要求的实车少于两台",
    "no_field_gain": "尚无实车改善证据",
}
FLAGS = {
    "regression_vs_current": "相对当前模型退化",
    "regression_vs_rules": "相对规则退化",
    "gain_vs_current": "较当前模型改善",
    "disagreement": "检测结果有差异",
    **{k + "_miss": v + "漏报" for k, v in NAMES.items()},
    **{k + "_false_alarm": v + "误报" for k, v in NAMES.items()},
}


def table(group, data, models):
    head = f"<h3>{GROUPS[group]} · {data['scored']} / {data['total']} 段已计分</h3>"
    if not data["scored"]:
        return f"<section>{head}<small>暂无可计分数据</small></section>"
    body = ""
    for name in MODES:
        version = models[name]["version"] if name in models else "400 ms"
        body += f"<tr><td>{NAMES[name]} {version}</td>"
        for kind in KINDS:
            v = data["detectors"][name][kind]
            delay = v["median_ms"]
            body += f"<td>{v['hits']} / {v['events']}</td><td>{delay if delay is not None else '—'}</td><td>{v['false_alarms']}</td>"
        body += "</tr>"
    return f"""<section>{head}<table><thead><tr><th>检测器</th>
    <th>冻结命中</th><th>中位 ms</th><th>误报</th><th>断流命中</th><th>中位 ms</th><th>误报</th></tr></thead>
    <tbody>{body}</tbody></table></section>"""


def detail(r):
    state = VERDICT[r["verdict"]]
    if r["origin"] != "simulation":
        state = f'<a href="review-{r["sample"]}.html">{state} · 打开标注页</a>'
    heading = f"{GROUPS[r['origin']]} / {escape(r['device'])}　<code>{r['recording'][:12]}</code>"
    flags = " · ".join([FLAGS[f] for f in r["flags"]] + list(r["limitations"]))
    body = ""
    if r["scores"]:
        for index, e in enumerate(r["events"]):
            delays = []
            for mode in MODES:
                delay = r["scores"][mode]["delays_ms"][index]
                delays.append("漏报" if delay is None else str(delay))
            body += f"<div>{TYPES[e['kind']]} [{e['start_ms']}, {e['end_ms']})　{' / '.join(delays)} ms</div>"
        for name, score in r["scores"].items():
            for a in score["false_alarms"]:
                body += f"<div>{NAMES[name]}误报 · {TYPES[a['kind']]} {a['at_ms']} ms</div>"
    if body:
        body = f"<details><summary>逐事件延迟 · 规则 / 当前 / 候选</summary>{body}</details>"
    return f'<div class="line"><span>{heading}</span>{state}</div><small>{flags}</small>{body}'


def priority(r):
    if not r["scores"]:
        return 0
    if any(f.endswith(("_miss", "_false_alarm")) or f.startswith("regression") for f in r["flags"]):
        return 1
    return 2 if r["flags"] else 3


def render(report):
    g = report["gate"]
    state = "暂缓准入" if g["status"] == "blocked" else "等待人工审批"
    why = " · ".join(REASONS[r] for r in g["reasons"]) or "满足离线初筛要求，仍需人工审核"
    tables = "".join(table(k, report["groups"][k], report["models"]) for k in GROUPS)
    rows = sorted(report["rows"], key=priority)
    cards = "".join(detail(r) for r in rows)
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>模型准入复核 · Nav2 Triage</title><style>{STYLE}
    section{{overflow:auto}}table{{min-width:630px;width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}}
    th,td{{padding:10px 6px;text-align:right;border-bottom:1px solid #edf1f5}}
    th:first-child,td:first-child{{text-align:left}}th,code{{color:#536879}}tbody tr:last-child{{background:#e8f6f3}}
    .line{{margin-top:16px}}details{{font-size:14px;padding:6px 0}}summary{{cursor:pointer;color:#125d8a}}
    .hero{{border-left:5px solid #be7022;background:#fff9f0}}.hero h3{{color:#8c450f}}
    </style><main><header><strong>NAV2 TRIAGE　 /　 EA-007</strong><h1>模型准入复核</h1>
    <small>样本快照 {report["dataset_sha256"][:16]}　 ·　 <a href="evaluation.json">查看评测明细</a></small></header>
    <section class="hero"><h3>{state}</h3>{why}<br><small>仅离线评测，设备运行版本保持不变。</small></section>
    <div class="grid"><article>录制总数<b>{len(rows)}</b></article><article>待处理或受限<b>{sum(priority(r) == 0 for r in rows)}</b></article>
    <article>漏报、误报或退化<b>{sum(priority(r) == 1 for r in rows)}</b></article>
    <article>满足覆盖的实车<b>{len(g["qualified_devices"])} / {g["minimum_devices"]}</b></article></div>
    {tables}<section><h3>复核队列</h3><small>待处理和困难案例优先。延迟只统计命中事件，起点来自独立标注或仿真注入计划。</small>
    {cards}</section></main></html>"""

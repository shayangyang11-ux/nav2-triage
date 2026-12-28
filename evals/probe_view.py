"""Offline side-by-side review of sample choice, observations and proposed assignments."""

from html import escape

from evals.retention_view import STYLE

NAMES = {
    "fixed": "固定输入",
    "ast": "源码分支规则",
    "deepseek": "DeepSeek Flash",
    "qwen": "Qwen3.7 Plus",
}
LABELS = {"false_stop": "误停", "missed_stop": "漏停", "no_flip": "未观察到翻转", None: "未通过"}
CSS = """
main{max-width:1160px}h2{font-size:20px;margin:0 0 12px}
pre{background:#122d40;color:#eff6fa;font:14px/1.7 monospace;padding:14px;border-radius:6px;overflow:auto}
mark{background:#f9dc9e;color:#182e40}table{width:100%;border-collapse:collapse;white-space:nowrap}
td,th{text-align:left;border-bottom:1px solid #dee6eb;padding:10px 14px 10px 0}
th,small{font-size:13px;color:#456278}summary{cursor:pointer}section{overflow:auto}
.warn{color:#a04113}.note{padding:10px 14px;background:#deefeb;border-left:4px solid #096c63}
code{color:#214661}h3{font-size:17px}a{margin-right:18px}
"""


def details(row, samples):
    predictions = " → ".join(f"{LABELS[a['hypothesis']]} L{a['line']}" for a in row["actions"])
    measures = []
    for item in row["measurements"]:
        key = item["probe"]
        measures.append(f"{key}　{samples[key]['stamp']} → {item['published_ms']} ms")
    line = (
        f" L{row['actions'][-1]['line']}"
        if row["decision"] and row["decision"] != "no_flip"
        else ""
    )
    label = LABELS[row["decision"]] + line
    if not row["decision"]:
        label += " · " + escape(row["reason"])
    elif not row["match"]:
        label += " · 漏检"
    elif not row["line_match"]:
        label += " · 行号不符"
    style = "" if row["line_match"] else "warn"
    return (
        f'<td>{"<br>".join(measures) or "—"}</td><td><strong class="{style}">{label}</strong>'
        f"<br><small>{predictions}</small></td>"
    )


def render(report):
    plans = report["strategies"]
    cases = report["cases"]
    total = len(cases)
    faults = sum(bool(c["witness"]) for c in cases)
    best = max(p["coverage"] for p in report["fixed_pairs"])
    start = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';base-uri 'none'">
<title>有限预算下的停车调查 · Nav2 Triage</title><style>{STYLE}{CSS}</style>
<main><header><small>NAV2 TRIAGE　 /　 EA-014　 /　 合成实验</small>
<h1>两次实验能否复现停车判定翻转&#xff1f;</h1>
每例从五种输入中选两种。调查时可见源码和输入条件。第 2、3 例共享源码且运行开关隐藏。
<p class="note">全部 10 对固定输入中表现最好的组合可复现 {best} / {faults} 个故障。
同一源码总选相同首项时最多首轮命中 {report["deterministic_first_ceiling"]} / {faults}。行号按预设标签单独评估。</p>
<a href="comparison.json">数值与证据索引</a><a href="providers.json">云端对照清单</a></header>
<section><h2>相同实验预算下的表现</h2><table><tr><th>选取策略</th><th>首轮触发</th>
<th>两轮触发</th><th>判定匹配</th><th>故障行匹配</th><th>提交误报</th><th>完成</th><th>请求 / 估算费用</th></tr>"""
    html = [start]
    for name, plan in plans.items():
        m = plan["summary"]
        cost = (
            "本地"
            if name in ("ast", "fixed")
            else (
                f"{m['turns']} 次 / "
                + ("计量不全" if m["unmetered"] else f"¥ {m['estimated_microcny'] / 1e6:.6f}")
            )
        )
        html.append(f"""<tr><td>{NAMES[name]}</td><td>{m["first"]} / {faults}</td>
<td>{m["found"]} / {faults}</td><td>{m["diagnosis"]} / {total}</td>
<td>{m["located"]} / {faults}</td><td>{m["false_alarm_proposals"] if len(plan["rows"]) == total else "—"}</td>
<td>{m["completed"]} / {total}</td><td>{cost}</td></tr>""")
    html.append(
        "</table><p>未观察到翻转只适用于已测的两种输入。仍须补采。未完成的案例保留在分母中。</p></section>"
    )
    for i, case in enumerate(cases):
        line = case["line"]
        witness = case["witness"]
        source = "\n".join(
            f"<mark>{escape(s)}</mark>" if n == line else escape(s)
            for n, s in enumerate(case["code"].splitlines(), 1)
        )
        label = LABELS[case["expected"]] if witness else "仅统计值变化"
        html.append(f"""<section><small>CASE 0{i + 1}　/　五项复算结果</small><h2>{label}　{witness or ""}</h2>
<pre>{source}</pre><table><tr><th>策略</th><th>输入 → 发布时刻</th><th>核验判定与各轮假设</th></tr>""")
        for name, plan in plans.items():
            view = (
                details(plan["rows"][i], report["samples"])
                if i < len(plan["rows"])
                else '<td colspan="2">已停止。未运行</td>'
            )
            html.append(f"<tr><td>{NAMES[name]}</td>{view}</tr>")
        html.append(f"""</table><details><summary>展开全部输入 · 当前时刻 {report["now_ms"]} ms。
超时条件为帧龄大于 {report["timeout_ms"]} ms</summary>""")
        for k, s in report["samples"].items():
            html.append(f"""<div class="line"><code>{k}</code><span>输入 {s["stamp"]}　到达 {s["arrival"]}
上一帧 {s["previous"]}　发布 {case["published_ms"][k]} ms</span></div>""")
        html.append("</details></section>")
    html.append(
        "<footer>仅核验合成时序。行号为定位建议。费用按项目预设费率估算。结果不能放行实车补丁。</footer></main></html>"
    )
    return "".join(html).encode()

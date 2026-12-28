"""Portable comparison with measured outcomes and unspent follow-up suggestions."""

from html import escape

from evals.retention_view import STYLE

STRATEGIES = {"greedy": "增强规则", "lookahead": "两步前瞻", "deepseek": "DeepSeek Flash"}
LABELS = {
    "preserve": "保留采集戳",
    "first_frame": "固定首帧",
    "previous_frame": "沿用前帧",
    "arrival": "使用到达戳",
    "advance_100ms": "非递增时加 100 ms",
    "floor_100ms": "向下取整至 100 ms",
    "arrival_on_repeat": "非递增时用到达戳",
    "ambiguous": "多解",
    "conflict": "预测均不符",
    "recheck": "需复核",
}
CSS = """
main{max-width:1180px} main,section{overflow-wrap:anywhere}
h2{font-size:19px;margin:0 0 10px}header{border-left:4px solid #096c63;padding-left:16px}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
td,th{text-align:left;vertical-align:top;padding:11px 14px 11px 0;border-bottom:1px solid #dfe8ed}
th,small{font-size:13px;color:#486473}section{overflow:auto}
td:first-child,th{white-space:nowrap}summary{cursor:pointer;color:#125d8a;margin:12px 0}
.warn{color:#a23d0f}.matrix{font:14px/1.6 monospace}.matrix td{white-space:nowrap}
aside{margin:12px 0;background:#f1f6fa;border-radius:5px;padding:12px}
"""


def ms(value):
    n = int(value)
    return f"{n // 1000000}.{n % 1000000:06d}".rstrip("0").rstrip(".")


def verdict(row, names):
    status = row["assessment"]
    if row["refuted_by"]:
        return '<span class="warn">留出观测推翻了初判</span>'
    if status != "recheck":
        return f"<strong>{LABELS[status]}</strong>"
    tokens = row.get("selections") or [None]
    token = tokens[-1]
    if token and token.startswith("h"):
        return f'<span class="warn">证据不足 · 拦截了「{LABELS[names[int(token[1:])]]}」</span>'
    return f'<span class="warn">未形成可采纳动作 · {escape(row["reason"])}</span>'


def recommendation(item):
    kind = item["kind"]
    if kind == "none":
        return ""
    if kind == "audit_alignment":
        return "核对同帧配对、时间域、初始化及未建模的写入。"
    if kind == "review_submission":
        return "已有唯一候选。请核对未通过的提交。"
    label = "建议另行复现" if kind == "new_replay" else "可追加检查"
    values = "　".join(f"{LABELS[k]} {ms(v)}" for k, v in item["predictions_ns"].items())
    return f"{label} {item['probe']}。各假设预测值为 {values} ms。未计入本轮。"


def render(report):
    panels = report["panels"]
    policies = report["policies"]
    names = report["hypotheses"]
    count = len(panels)
    scope = (
        "已核验仿真归档"
        if report["scope"] == "archived_demo"
        else "用户提供的配对观测 · 仅核对 Git 入口"
    )
    html = [
        f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';base-uri 'none'">
<title>时间戳假设验证 · Nav2 Triage</title><style>{STYLE}{CSS}</style><main>
<header><small>NAV2 TRIAGE　/　EA-016　/　{scope}</small>
<h1>两次取证能区分哪些时间戳行为&#xff1f;</h1>
七种假设共享一张预测表。每次仅揭示所选记录的末帧发布时间戳。调查结束后核对全部剩余记录。
</header><section><h2>同等预算下的结果</h2><table>
<tr><th>策略</th><th>唯一且复核通过</th><th>一次即定位</th><th>取证次数</th><th>未完成</th><th>调用与估算费用</th></tr>"""
    ]
    for key, policy in policies.items():
        s = policy["summary"]
        cost = (
            "本地"
            if key != "deepseek"
            else (
                f"{s['attempts']} 次 · "
                + (f"¥ {s['estimated_microcny'] / 1e6:.6f}" if s["metered"] else "用量不全")
            )
        )
        html.append(f"""<tr><td>{STRATEGIES[key]}</td><td><strong>{s["verified"]} / {count}</strong></td>
<td>{s["first"]}</td><td>{s["probes"]}</td><td>{count - s["cases"] + s["incomplete"]}</td><td>{cost}</td></tr>""")
    html.append(
        "</table><p>多解或冲突时保留不确定性。取证次数仅指揭示归档结果的次数。费用使用项目预设费率。</p></section>"
    )
    for i, panel in enumerate(panels):
        html.append(
            f"<section><small>调查 {i + 1:02d}　/　{panel['source_count']} 份观测</small><h2>{escape(panel['label'])}</h2>"
        )
        html.append("<table><tr><th>策略</th><th>所选记录与仍相容的解释</th><th>核验结果</th></tr>")
        notes = []
        for key, policy in policies.items():
            if i >= len(policy["rows"]):
                html.append(f'<tr><td>{STRATEGIES[key]}</td><td colspan="2">停止后未运行</td></tr>')
                continue
            r = policy["rows"][i]
            path = "<br>".join(
                f"<strong>{h['probe']} · {ms(h['published_ns'])} ms</strong>　"
                + ("、".join(LABELS[t] for t in h["remaining"]) or "无匹配")
                for h in r["history"]
            )
            html.append(
                f"<tr><td>{STRATEGIES[key]}</td><td>{path}</td><td>{verdict(r, names)}</td></tr>"
            )
            if note := recommendation(r["followup"]):
                notes.append(f"<aside>{STRATEGIES[key]}　{note}</aside>")
        html.append("</table>" + "".join(notes))
        html.append(
            '<details><summary>查看完整预测表和事后揭示的实测值 · ms</summary><table class="matrix"><tr><th>编号</th>'
        )
        html.extend(f"<th>h{j} · {LABELS[name]}</th>" for j, name in enumerate(names))
        html.append("<th>实测</th></tr>")
        for probe, predicted in panel["predictions_ns"].items():
            value = panel["evidence"][int(probe[1:])]["published_ns"]
            html.append(
                f"<tr><td>{probe}</td>"
                + "".join(
                    f"<td><strong>{ms(v)}</strong></td>" if v == value else f"<td>{ms(v)}</td>"
                    for v in predicted
                )
                + f"<td>{ms(value)}</td></tr>"
            )
        html.append("</table></details></section>")
    if masks := report["masks"]:
        html.append(f"<section><h2>缺失两份记录 · {len(masks)} 次派生回放</h2>")
        for key in ("greedy", "lookahead"):
            resolved = sum(m[key]["unique"] for m in masks)
            probes = sum(m[key]["inspections"] for m in masks)
            orders = sum(m[key]["order_matches"] for m in masks)
            html.append(
                f'<div class="line">{STRATEGIES[key]}<span>通过 {resolved} 次　取证 {probes} 次　更换编号后通过 {orders} / {len(masks) * 24}</span></div>'
            )
        html.append("<details open><summary>两种策略结论不同的回放</summary>")
        for m in masks:
            if m["greedy"]["assessment"] == m["lookahead"]["assessment"]:
                continue
            omitted = "、".join("p" + str(j) for j in m["hidden"])
            label = escape(panels[m["panel"]]["label"])
            html.append(f"<aside>{label}　缺少 {omitted}")
            for k in ("greedy", "lookahead"):
                path = " → ".join(m[k]["probes"])
                left = "、".join(LABELS[v] for v in m[k]["remaining"])
                html.append(f"<br>{STRATEGIES[k]}　{path}　{left}")
            html.append("</aside>")
        html.append(
            "</details><p>每组对四份可选记录的编号做全部 24 种排列。只检查同分选择对结果的影响。</p>"
        )
        html.append("<small>重复使用同一批观测。没有增加独立案例或模型请求。</small></section>")
    html.append(
        '<footer><a href="comparison.json">证据、假设和复核记录</a>　只说明末帧时间行为与观测相容。不能认定唯一根因或放行部署。</footer></main></html>'
    )
    return "".join(html).encode()

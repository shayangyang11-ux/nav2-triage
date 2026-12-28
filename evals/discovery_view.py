"""Standalone private review. No raw operator source or external assets."""

from html import escape

from evals.retention_view import STYLE

METHODS = {"static": "跨文件静态推导", "flash": "DeepSeek Flash", "imported": "本地导入提案"}
NAMES = {
    "midpoint": "两帧时间取中点",
    "age_cap": "把帧龄限制在 80 ms 内",
    "epoch_mix": "拼接不同帧的秒与纳秒",
    "telemetry": "对照 · 仅计算遥测值",
    "contradiction": "反例 · 后续观测与源码不符",
    "local": "本地工程",
}
STATUS = {
    "novel_candidate": "新候选通过复核",
    "known_compatible": "已有规则可以解释",
    "refuted": "留出观测推翻",
    "visible_mismatch": "不符合已知观测",
    "insufficient": "独立输入不足",
    "unbound_line": "行号无法绑定",
    "no_proposal": "未给出公式",
    "invalid": "不支持的表达式",
}
CSS = """
main{max-width:1160px}header{border-left:4px solid #096c63;padding-left:18px}
h2{font-size:19px;margin:2px 0 10px}section{overflow:auto}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
td,th{vertical-align:top;text-align:left;border-bottom:1px solid #e0e9ed;padding:10px 14px 10px 0}
th{color:#456278;font-size:13px;white-space:nowrap}td:first-child{white-space:nowrap}
code{overflow-wrap:anywhere;color:#214661}details{margin-top:14px}
summary{cursor:pointer;color:#125d8a}aside{background:#edf5f6;padding:12px;margin:12px 0}
.warn{color:#a43f18}tr.alert{background:#fff3e7}p{overflow-wrap:anywhere}
footer{padding-bottom:24px}a{margin-right:12px}
"""


def ms(raw):
    if raw is None:
        return "—"
    n = int(raw)
    return f"{n // 1000000}.{n % 1000000:06d}".rstrip("0").rstrip(".")


def method_row(name, result):
    proposal = result.get("proposal")
    expr = escape(proposal["expression"]) if proposal else "—"
    source = result.get("site")
    location = f"{escape(source['file'])} · L{source['line']}" if source else "—"
    if result.get("location_match") is False:
        location += ' <span class="warn">定位不符</span>'
    status = result["status"]
    style = "" if status in ("novel_candidate", "known_compatible") else "warn"
    return f"""<tr><td>{METHODS[name]}</td><td><code>{expr}</code><br><small>{location}</small></td>
<td><strong class="{style}">{STATUS[status]}</strong></td></tr>"""


def evidence(case):
    checks = {k: r["checks"] for k, r in case["methods"].items() if "checks" in r}
    failed = {j for r in case["methods"].values() for j in r.get("mismatches", [])}
    expanded = " open" if failed else ""
    html = [
        f"<details{expanded}><summary>观测与预测 · ms</summary><table><tr><th>序号</th><th>采集</th><th>到达</th><th>发布</th>"
    ]
    html.extend(f"<th>{METHODS[key]}</th>" for key in checks)
    html.append("<th>超时判定差异</th></tr>")
    for obs in case["observations"]:
        i = obs["index"]
        row = obs["values"]
        label = "留出" if obs["reserved"] else "可见"
        style = "alert" if i in failed else ""
        html.append(
            f'<tr class="{style}"><td>{label} {i + 1}</td><td>{ms(row["stamp"])}</td><td>{ms(row["arrival"])}</td><td>{ms(obs["published_ns"])}</td>'
        )
        for records in checks.values():
            chk = records[i]
            value = ms(chk["expected_ns"])
            html.append(
                f"<td>{value}</td>" if chk["match"] else f'<td class="warn">{value} &times;</td>'
            )
        interval = obs["impact"]
        change = "—"
        if interval:
            direction = "提前" if interval["direction"] == "earlier" else "推迟"
            change = f"{direction} · [{ms(interval['start_ns'])}, {ms(interval['end_ns'])}]"
        html.append(f"<td>{change}</td></tr>")
    html.append("</table></details>")
    return "".join(html)


def render(report):
    local = report["cases"][0]["label"] == "local"
    scope = "本地工程 · 采集方声明" if local else "受控合成对照"
    html = [
        f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';base-uri 'none'">
<title>时间戳机制调查 · Nav2 Triage</title><style>{STYLE}{CSS}</style>
<main><header><small>NAV2 TRIAGE　/　EA-017　/　{scope}</small>
<h1>现有七种规则解释不了的时间戳变化</h1>
先根据源码和前三组输入提出公式。锁定提案后逐条核对其余观测。任何反例都阻止采纳。
</header><section><h2>提案复核</h2>
<table><tr><th>方法</th><th>新候选</th><th>新候选行号匹配</th><th>已有规则相容</th><th>留出观测推翻</th></tr>"""
    ]
    for key, s in report["summary"].items():
        count = "未标注" if local else s["located"]
        html.append(
            f"<tr><td>{METHODS[key]}</td><td>{s['novel']}</td><td>{count}</td><td>{s['compatible']}</td><td>{s['refuted']}</td></tr>"
        )
    if meter := report["metering"]:
        fee = f"¥ {meter['estimated_microcny'] / 1e6:.6f}" if meter["known"] else "计量不足"
        html.append(
            f"</table><p>本地回放 · {meter['requests']} 次原始请求 · 预设费率估算 {fee}</p>"
        )
    else:
        html.append("</table>")
    if timeout := report["timeout_ns"]:
        html.append(
            f"<small>阈值 {ms(timeout)} ms。假设该帧持续为最新帧。表中闭区间内两种时间戳的过期判断不同。未测量制动响应。</small>"
        )
    else:
        html.append("<small>未指定阈值。仅核对时间戳。</small>")
    html.append("</section>")
    for i, c in enumerate(report["cases"], 1):
        known = "、".join(c["known"]["remaining_all"]) or "无"
        html.append(
            f"<section><small>调查 {i:02d}　/　复核后仍相容的原规则 · {escape(known)}</small><h2>{NAMES[c['label']]}</h2>"
        )
        if local:
            html.append(
                f"<p><code>{escape(c['binding']['topic'])}　{escape(c['binding']['commit'])}</code></p>"
            )
        html.append("<table><tr><th>来源</th><th>预测公式 · ns / 引用位置</th><th>结果</th></tr>")
        html.extend(method_row(k, v) for k, v in c["methods"].items())
        html.append("</table>")
        if any(v["status"] == "refuted" for v in c["methods"].values()):
            html.append(
                '<aside class="warn">已撤回不符合留出观测的公式。请核查运行版本、条件分支与同帧配对。</aside>'
            )
        html.append(evidence(c) + "</section>")
    html.append(
        '<footer><a href="review.json">完整证据与引用</a>相容性只覆盖所给记录。行号和公式不能独立证明现场根因或批准部署。</footer></main></html>'
    )
    return "".join(html).encode()

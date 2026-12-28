"""Self-contained evidence review for a small set of versioned publishers."""
# ruff: noqa: RUF001

from html import escape

from evals.retention_view import STYLE

TITLES = {
    "missed_stop": "过期帧被放行",
    "false_stop": "新鲜帧触发误停",
    "no_regression_observed": "本组未见回归",
    "review_conflict": "证据分歧，需人工复核",
}
ADVICE = {
    "missed_stop": "核对重复时间戳分支。逐帧保留采集时间，检查补算时间是否掩盖过期帧。保留旧帧停车对照。",
    "false_stop": "核对跨帧缓存的键和更新条件。检查同一坐标系下连续新帧是否复用了首帧时间。",
    "no_regression_observed": "保留全部保护检查。本组仅覆盖已登记的仿真输入。",
    "review_conflict": "核对两个探测时刻、发布者身份、其余失败检查与配置，暂缓归因。",
}
ORDER = {"source": "按源码线索", "old_frames": "固定先查旧帧", "recovery": "固定先查恢复"}
ARM = {"old_frames": "真实过期输入", "recovery": "新鲜输入恢复"}
CASES = {"event-anchors": "事件时序", "boundary-jitter": "边界抖动"}


def ages(sample, field):
    return " / ".join(f"{(tick - sample[field]) / 1e6:g}" for tick in sample["ticks"])


def table(row):
    lines = []
    for key in row["order"]:
        for p in row["probes"][key]["samples"]:
            tag = (
                "bad"
                if p["stopped"] != ((True, True) if key == "old_frames" else (False, False))
                else ""
            )
            state = " / ".join("停车" if b else "放行" for b in p["stopped"])
            lines.append(f"""<tr class="{tag}"><td>{ARM[key]}</td><td>{CASES[p["scenario"]]}</td>
            <td>{ages(p, "input_stamp")}</td><td>{ages(p, "published_stamp")}</td>
            <td>{p["limit_ns"] / 1e6:g}</td><td>{state}</td></tr>""")
    return f"""<div class="scroll"><table><tr><th>输入</th><th>时序</th><th>入口帧龄</th><th>发布帧龄</th>
    <th>超时阈值</th><th>监测输出</th></tr>{"".join(lines)}</table></div>"""


def card(row):
    name = escape(row["candidate"]["name"])
    verdict = row["decision"]
    failed = row["failed_checks"]
    lines = "、".join(str(i) for i in row["source"]["writes"]) or "未发现直接写入"
    css = "warning" if failed or verdict == "review_conflict" else ""
    replay = ""
    for call in row["calls"]:
        if call["tool"] != "isolate_stamp":
            continue
        facts = {f["name"]: f["value"] for f in call["result"]["facts"]}
        pairs = [
            (facts[f"published_{i}_stale"], facts[f"restored_{i}_stale"])
            for i in range(1, 5)
            if f"published_{i}_stale" in facts
        ]
        total = len(pairs) * 2
        replay = f"""<aside><strong>只替换末帧的消息头</strong>　按发布戳计算，{sum(int(a) for a, _ in pairs)} / {total} 个探测点超时。
        恢复为入口采集戳后，{sum(int(b) for _, b in pairs)} / {total} 个探测点超时。到达时刻、探测时刻与阈值不变。</aside>"""
    issues = "".join(
        f"<li>{CASES[f['case']]} · {escape(f['arm'])} · {escape(f['reason'])} · <code>{f['recording'][:16]}</code></li>"
        for f in failed
    )
    diff = "\n".join(
        f'<span class="{"plus" if line.startswith("+") else "minus" if line.startswith("-") else ""}">{escape(line)}</span>'
        for line in row["diff"].splitlines()
    )
    return f"""<section class="{css}"><div class="line"><strong>{name}</strong><small>原始门禁　{row["total"] - len(failed)} / {row["total"]} 通过</small></div>
    <h2>{TITLES[verdict]}</h2><p>{ADVICE[verdict]}</p>
    <small>候选源码时间戳写入行　{lines}　·　先查{ARM[row["order"][0]]}</small>
    {table(row)}{replay}
    <details><summary>源码差异与失败证据 · {len(failed)} 项失败</summary>
    <pre>{diff}</pre><ul>{issues}</ul><small>源码 SHA-256　{row["candidate"]["sha256"]}<br>
    调查 ID　{row["run_id"]}</small></details></section>"""


def render(report):
    rows = sorted(report["versions"], key=lambda r: list(TITLES).index(r["decision"]))
    scores = report["first_counterexample"]
    compare = "".join(
        f"<tr><td>{ORDER[k]}</td><td>{scores[k]['first']}</td><td>{scores[k]['second']}</td><td>{scores[k]['none']}</td></tr>"
        for k in ORDER
    )
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline'">
    <title>修复反例调查 · Nav2 Triage</title><style>{STYLE}{CSS}</style>
    <main><header><div class="line"><strong>NAV2 TRIAGE　/　EA-013</strong><a href="inquiry.json">调查回执与实验摘要</a></div>
    <h1>恢复通行后，旧帧还能触发停车吗？</h1>
    已核验 Nav2 与 Gazebo 仿真归档 · 本地源码静态检查 · 独立进程数值复算</header>
    <div class="grid"><article>候选版本<b>{len(rows)}</b></article>
    <article>原始检查<b>{sum(r["total"] for r in rows)}</b></article>
    <article>门禁失败项<b>{sum(len(r["failed_checks"]) for r in rows)}</b></article></div>
    <p>帧龄和阈值单位为毫秒，斜线两侧对应先后两次探测。表中标色行显示与预期保护响应不符的情况。</p>
    {"".join(card(row) for row in rows)}
    <section><h2>先查哪项更容易发现反例？</h2>
    <div class="scroll"><table><tr><th>检查顺序</th><th>首项发现</th><th>次项发现</th><th>未发现</th></tr>{compare}</table></div>
    <p>一次检查覆盖同一输入在两种时序下的表现。三种顺序都核对全部记录。该比较只衡量发现次序，不能证明减少仿真次数或人工耗时。</p></section>
    <footer>源码行仅作审查线索。数值实验只复算消息时效，不运行候选代码，不验证整车制动，不授予部署许可。</footer></main></html>"""


CSS = """
h2{margin:12px 0 6px;font-size:21px}.line{border:0;padding:0}
.warning{border-left:4px solid #b55620}.warning h2{color:#973a12}
.scroll{overflow-x:auto}table{border-collapse:collapse;white-space:nowrap;font-variant-numeric:tabular-nums;width:100%;text-align:left}
td,th{padding:10px;border-bottom:1px solid #e0e8ed}th{font-weight:550;color:#48677e}
.bad{background:#fff1e7;color:#8d3817}aside{margin:15px 0;background:#eff6fa;padding:14px;border-radius:7px}
summary{color:#145b94;cursor:pointer}details{margin-top:16px;overflow-wrap:anywhere}
pre{background:#102332;color:#cfdfef;padding:14px;overflow:auto;border-radius:7px}.plus{color:#88e1bd}.minus{color:#ffb79f}
@media(max-width:650px){main{padding:14px}h1{font-size:24px}.grid{grid-template-columns:repeat(3,1fr)}article{padding:10px}}
"""

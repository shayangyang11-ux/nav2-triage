"""Self-contained EA timing evaluation. Only typed numbers and verified digests are shown."""

from html import escape


def render(report):
    config = report["config"]
    summary = report["summary"]
    cards = []
    for mode, name in (("repeat_only", "仅检查时间戳"), ("combined", "时间戳 + 接收间隔")):
        s = summary[mode]
        cards.append(f"""<article><b>{name}</b><h2>{s["hits"]} / {s["events"]} 次命中</h2>
        漏报 {s["misses"]}　误报 {s["false_alarms"]}　响应落入窗口 {s["responses_in_window"]} / {s["known_responses"]}<br>
        逐事件覆盖起点和响应　{s["onset_and_response"]} / {s["known_responses"]}<br>
        <b>每份录制只保留首窗　{s["first_window_coverage"]} / {s["known_responses"]}</b></article>""")
    rows = []
    for i, trial in enumerate(report["trials"], 1):
        for idx, event in enumerate(trial["scores"]["combined"]["events"]):
            label = event["label"]
            kind = "时间戳冻结" if label["kind"] == "header_repeated" else "接收中断"
            old = trial["scores"]["repeat_only"]["events"][idx]
            delay = event["delay_ms"]
            at = label["response_ms"]
            margin = (
                event["alert"]["at_ms"] + config["post_ms"] - at
                if at is not None and event["alert"]
                else None
            )
            status = "命中" if old["alert"] else "漏报"
            check = {True: "覆盖", False: "未覆盖", None: "无法比较"}[event["response_in_window"]]
            if event["response_in_window"] and not event["onset_and_response"]:
                check = "起点截断"
            retained = {True: "覆盖", False: "未覆盖", None: "无法比较"}[event["in_first_window"]]
            rows.append(f"""<tr><td>{i:02d}　<code>{escape(trial["recording_sha256"][:10])}</code></td>
            <td>{trial["timeout_ms"]} ms</td><td>{kind}</td><td>{status}</td>
            <td>{str(delay) + " ms" if delay is not None else "漏报"}</td>
            <td>{str(at - label["start_ms"]) + " ms" if at is not None else "—"}</td>
            <td class="{"good" if check == "覆盖" else "warn"}">{check}
            {f"{margin:+d} ms" if margin is not None else ""}</td>
            <td class="{"good" if retained == "覆盖" else "warn"}">{retained}</td></tr>""")
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>接收异常留证评测 · Nav2 Triage</title><style>
body{{margin:4vw auto;width:94%;max-width:1180px;color:#16334a;background:#f1f5f7;
font:15px/1.7 system-ui,sans-serif;font-variant-numeric:tabular-nums}}
header,article,section{{border-radius:12px;background:#fff;border:1px solid #d9e4e8;padding:20px}}
header{{background:#123047;color:#fff}}header b{{color:#7de4d0;letter-spacing:2px}}
h1,h2{{margin:.3em 0}}h1{{font-size:26px}}h2{{font-size:22px}}
main{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(360px,100%),1fr));gap:14px;margin:14px 0}}
section{{overflow:auto}}table{{width:100%;border-collapse:collapse;text-align:left;white-space:nowrap}}
th,td{{padding:10px;border-bottom:1px solid #dce5eb}}th{{background:#edf4f8;font-size:14px}}
.good,article b{{color:#006b62}}.warn{{color:#a5421b;font-weight:bold}}
p,code{{font-size:13px;color:#4d667b}}</style>
<header><b>NAV2 TRIAGE　/　EA-001　·　离线回放</b><h1>异常留证与停车响应覆盖</h1>
{len(report["trials"])} 份走廊仿真录制　·　重复 {config["repeat_ms"]} ms　·　静默 {config["silence_ms"]} ms
·　触发前 {config["pre_ms"]} ms / 后 {config["post_ms"]} ms</header>
<main>{"".join(cards)}</main><section><table><thead><tr><th>录制 / 摘要</th>
<th>监测阈值</th><th>注入事件</th><th>原规则</th><th>新规则延迟</th><th>监测器响应</th>
<th>逐事件覆盖 / 后窗余量</th><th>仅首窗</th></tr></thead><tbody>{"".join(rows)}</tbody></table></section>
<p>延迟从注入开始计。余量为窗口结束时间减去监测器报告无效源的时间。窗口右端不包含在内。响应只代表监测状态切换。</p>
<p>检测仅接收扫描到达时刻与时间戳。评分使用独立注入标记。仿真时钟下按到帧或空闲 {report["poll_ms"]} ms 轮询。
逐事件列按每次命中独立估计。仅首窗列按每份录制的首次报警估计能否同时保留异常起点与响应。首个误报也会占用窗口。
未测板端调度、存储压力或真机误报率。</p>
<p>逐事件数据及完整指纹见同目录 evaluation.json。</p></html>"""

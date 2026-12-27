"""Self-contained retention report. Links are relative to the evidence directory."""

STYLE = """
*{box-sizing:border-box}body{margin:0;background:#f4f7fa;color:#182e40;font:15px/1.6 system-ui,sans-serif}
main{max-width:1060px;margin:auto;padding:40px 5%}header,section{margin:22px 0}
small,footer{color:#536879}strong{color:#096c63}h1,h3{margin:6px 0}h1{font-size:30px}
section,article{background:white;padding:18px;border:1px solid #d7e1eb;border-radius:10px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(146px,1fr));gap:10px}
b{display:block;font:600 24px/1.5 system-ui;font-variant-numeric:tabular-nums}
.bar{position:relative;background:#e6ecf2;border-radius:4px;height:26px;margin:16px 0}
i{position:absolute;height:100%;background:#86d6c5;border-radius:3px}
i.drop{background:#c2cbd5}i.onset,i.response{width:3px;background:#244371;top:-3px;height:32px}
i.response{background:#b04e11}a{color:#125d8a;text-underline-offset:3px}
.line{display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px;padding:7px 0;border-top:1px solid #edf1f5}
"""
REASONS = {
    "unknown_response": "响应未知",
    "byte_limit": "超出字节预算",
    "empty": "空窗",
    "missing_prior_scan": "缺少起点前扫描",
    "missing_response": "缺少监控响应",
    "outside_windows": "未在同一时窗",
}
ACTIONS = {"window_limit": "段数不足", "duration_limit": "时长不足"}


def recording(row, i):
    start = row["start_ms"]

    def percent(ms):
        return 100 * ms / (row["end_ms"] - start)

    bars = []
    lines = []
    for c in row["clips"]:
        n = c["index"] + 1
        left = percent(c["start_ms"] - start)
        width = percent(c["end_ms"] - c["start_ms"])
        style = "" if c["status"] == "saved" else "drop"
        bars.append(f'<i class="{style}" style="left:{left:.4f}%;width:{width:.4f}%"></i>')
        prefix = f"recording-{i:02d}/episode-{n}/incident"
        content = REASONS.get(c["status"])
        if not content:
            state = "资料不完整" if c["preflight"] == "partial" else "已读回"
            content = (
                f"{c['messages']} 条 · {c['bytes']:,} B · {state}　"
                f'<a href="{prefix}.json">清单</a>　<a href="{prefix}.mcap" download>MCAP</a>'
            )
        lines.append(
            f'<div class="line"><span>片段 {n}　{c["start_ms"]}-{c["end_ms"]} ms</span><span>{content}</span></div>'
        )
    events = []
    for event in row["events"]:
        label = event["label"]
        for key, cls in (("start_ms", "onset"), ("response_ms", "response")):
            if label[key] is not None:
                bars.append(
                    f'<i class="{cls}" style="left:{percent(label[key] - start):.4f}%" title="{label[key]} ms"></i>'
                )
        name = "冻结" if label["kind"] == "header_repeated" else "断流"
        n = event["covered_by"]
        result = REASONS[event["reason"]] if n is None else f"<strong>片段 {n + 1} 已留证</strong>"
        events.append(f"{name}　{result}")
    for d in row["decisions"]:
        if d["action"] in ACTIONS:
            lines.append(f"<div>{d['at_ms']} ms · {ACTIONS[d['action']]}。未分配新时窗</div>")
    return f"""<section><small>仿真 {i:02d}　/　监控超时 {row["timeout_ms"]} ms　/　{row["recording_sha256"][:12]}</small>
    <h3>{"　　 ".join(events)}</h3><div class="bar">{"".join(bars)}</div>{"".join(lines)}</section>"""


def render(report):
    s = report["summary"]
    limits = report["limits"]
    known = s["known_responses"]
    cards = [
        ("异常命中", f"{s['hits']} / {s['events']}"),
        ("首窗理论覆盖", f"{s['first_window_coverage']} / {known}"),
        ("同段实测留证", f"{s['retained']} / {known}"),
        ("导出片段", s["clips"]),
        ("MCAP 总量", f"{s['mcap_bytes'] / 1024:.1f} KiB"),
    ]
    tiles = "".join(f"<article>{name}<b>{v}</b></article>" for name, v in cards)
    sections = "".join(recording(row, i) for i, row in enumerate(report["trials"], 1))
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>Nav2 Triage · 多段留证</title>
    <style>{STYLE}</style><main><header><strong>NAV2 TRIAGE　 /　 EA-002</strong>
    <h1>扫描异常的多段留证</h1>走廊仿真 · 离线回放　 /　 单份录制最多 {limits["max_windows"]} 段、
    {limits["max_duration_ms"]} ms、{limits["max_mcap_bytes"]:,} B</header>
    <div class="grid">{tiles}</div><p>首窗只比较时间范围。实测要求从同一文件读回异常前扫描和对应监控响应。响应未知的事件不计入覆盖率。</p>
    <small>误报 {s["false_alarms"]}　·　未分配告警 {s["refused_alarms"]}　·　超出字节预算 {s["byte_limit"]} 段　·　预检资料不完整 {s["partial"]} 段</small>
    <p>绿色为留存时窗。灰色为未写入时窗。蓝线标注异常起点。橙线标注监控响应。</p>
    {sections}<footer>片段只包含控制链、扫描和监控数据。缺少导航任务状态。留证结果不能单独证明停车根因。
    <a href="evaluation.json">查看逐事件记录和校验值</a></footer></main></html>"""

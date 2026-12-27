"""Static device review beside the standard NT report."""

from html import escape

from evals.retention_view import STYLE


def render(link, index, side):
    sensors = side["sensors"] or {}
    stats = side["stats"] or {}
    version = side["version"] or "未加载"
    label = "ROS 2 采集" if side["mode"] == "ros2" else "离线回放"
    failure = side["failure"]
    state = f"旁路降级 · {escape(failure)}" if failure else "旁路完成"
    latency = stats.get("p95_submit_to_reply_ns")
    delay = "—" if latency is None else f"{latency / 1e6:.2f} ms"
    cards = [
        ("扫描帧", sensors.get("scans", "—")),
        ("里程计帧", sensors.get("odometry", "—")),
        ("队列峰值", stats.get("queue_high_water", "—")),
        ("往返 P95", delay),
    ]
    tiles = "".join(f"<article>{k}<b>{v}</b></article>" for k, v in cards)
    events = []
    for e in link["alerts"] or []:
        kind = "时间戳重复" if e["kind"] == "header_repeated" else "扫描断流"
        window = "留存时间范围内" if e["within_window"] else "留存时间范围外"
        events.append(
            f'<div class="line"><span>+{e["at_ms"] / 1000:.3f} s　{kind}</span><span>{window}</span></div>'
        )
    text = "".join(events) or ("模型结果不可用" if failure else "本轮没有模型告警")
    channels = "".join(
        f'<div class="line"><code>{escape(topic)}</code><span>{n} 条</span></div>'
        for topic, n in sorted(index.counts.items())
    )
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Nav2 Triage · 设备观测</title><style>{STYLE}code{{overflow-wrap:anywhere}}
    h1{{overflow-wrap:anywhere}}.line{{gap:12px}}</style><main>
    <header><strong>NAV2 TRIAGE　 /　 EA-005</strong><h1>{escape(index.device_id)} · 设备观测</h1>
    {label}　 /　 {index.state}　 /　 {state}　 /　 模型 {version}</header>
    <div class="grid">{tiles}</div><section><h3>模型告警</h3>{text}
    <small>时间相对采集开始。模型观察整个任务。落在留存时间范围内并不能证明停车原因。</small></section>
    <section><h3>已封存的 MCAP</h3>{channels}<small>SHA-256　<code>{index.recording.sha256}</code></small></section>
    <section><h3>NT 工单</h3>预检 {link["coverage"]}　 /　 <a href="report.html">查看独立调查报告</a>
    <p>工单　<code>{link["case_id"]}</code><br>版本　<code>{link["revision_id"]}</code></p>
    <a href="link.json">核对工单关联</a>　/　<a href="edge.json">设备观测记录</a></section></main></html>"""

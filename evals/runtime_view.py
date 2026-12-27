"""Local process telemetry. The authoritative recording report lives next to this page."""

from html import escape

from evals.retention_view import STYLE

REASONS = {
    "deadline": "超时",
    "worker_lost": "进程退出",
    "queue_full": "队列满",
    "startup_failed": "启动失败",
    "alert_limit": "告警超限",
    "circuit_open": "熔断冷却",
    "protocol_error": "响应无效",
    "model_unavailable": "模型不可用",
    "dispatch_failed": "调度失败",
}


def row(r, i):
    s = r["stats"]
    reason = s["failure"]
    status = REASONS[reason] if reason else "完成"
    cls = "bad" if reason else ""

    def unit(key, scale):
        return "—" if s[key] is None else f"{s[key] / scale:.2f}"

    alerts = "—" if reason else str(len(r["alerts"]))
    return f"""<tr><td>{i:02d} · {s["pid"] or "—"}</td><td class="{cls}">{status}</td>
    <td>{s["completed"]} / {s["received"]}</td><td>{s["queue_high_water"]}</td><td>{alerts}</td>
    <td>{unit("p95_step_ns", 1000)}</td><td>{unit("p95_submit_to_reply_ns", 1000000)}</td>
    <td>{unit("child_cpu_ns", 1000000)}</td><td>{unit("child_peak_bytes", 1048576)}</td></tr>"""


def render(report):
    rules = report["rules"]
    budget = report["budget"]
    sessions = report["sessions"]
    rows = "".join(row(r, i) for i, r in enumerate(sessions, 1))
    host = escape(f"{report['system']} / {report['machine']} / Python {report['python']}")
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>Nav2 Triage · 推理进程</title>
    <style>{STYLE}
    section{{overflow:auto}}table{{border-collapse:collapse;white-space:nowrap;width:100%;font-size:14px}}
    td,th{{padding:12px 6px;text-align:right;border-bottom:1px solid #e0e7ee;font-variant-numeric:tabular-nums}}
    td:first-child,th:first-child{{text-align:left}}th{{color:#536879}}.bad{{color:#a7480a}}
    </style><main><header><strong>NAV2 TRIAGE　 /　 EA-004</strong>
    <h1>推理进程与规则留证</h1>{host}　·　加速回放</header>
    <div class="grid"><article>规则留证<b>{rules["retained"]} / {rules["known_responses"]}</b></article>
    <article>旁路降级<b>{report["failed"]} / {len(sessions)}</b></article>
    <article>队列容量<b>{budget["queue_size"]}</b></article>
    <article>响应时限<b>{budget["deadline_ms"]} ms</b></article></div>
    <section><h3>逐次录制</h3><table><thead><tr>
    <th>序号 · PID</th><th>旁路</th><th>完成 / 输入</th><th>队列峰值</th><th>告警</th>
    <th>单步 μs</th><th>往返 ms</th><th>CPU ms</th><th>峰值 MiB</th>
    </tr></thead><tbody>{rows}</tbody></table>
    <p>单步和往返列显示最近至多 1,024 次响应的 P95。往返含排队和跨进程通信。内存为子进程启动以来的峰值。短任务 CPU 计时可能低于系统分辨率。</p>
    <small>回放按最快速度提交。降级时整份模型预测作废。规则片段独立导出。结果仅代表本机。</small></section>
    <footer><a href="index.html">检查规则留证与片段</a>　/　<a href="runtime.json">查看进程与模型记录</a></footer></main></html>"""

"""Offline comparison of event coverage and measured worker costs."""
# ruff: noqa: RUF001

from evals.retention_view import STYLE

CASES = {
    "slow_normal": "低频正常",
    "busy_normal": "带抖动的正常扫描",
    "freeze": "扫描时间戳冻结",
    "scan_gap": "扫描单路断流",
    "shared_gap": "扫描与里程计同时中断",
    "cold_gap": "启动两帧后断流",
    "short_gap": "短时扫描断流",
}
NAMES = {
    "fixed": "固定 400 ms",
    "calibrated": "按扫描周期",
    "current": "当前模型",
    "candidate": "候选模型",
}
REASONS = {
    "wrong_target": "平台不符",
    "unpaced": "仅做协议快检",
    "worker_failure": "推理进程失败",
    "divergence": "输出与参考实现不一致",
    "miss": "漏报",
    "false_alarm": "区间外或多余告警",
    "late_reply": "回包晚于事件窗口",
    "p95_submit_to_reply_ns": "往返超预算",
    "child_peak_bytes": "子进程内存超预算或缺测",
    "startup_ns": "启动超时",
    "p95_lag_ns": "投递延迟超预算",
    "cpu_percent_one_core": "CPU 超预算",
}


def cell(score):
    if score is None:
        return "<td class='bad'>无效</td>"
    extra = len(score["false_alarms"])
    result = "漏报" if score["miss"] else "无告警"
    if score["delay_ms"] is not None:
        result = f"{score['delay_ms']} ms"
    if extra:
        result = (
            result + " · " if score["miss"] or score["delay_ms"] is not None else ""
        ) + f"误报 {extra}"
    style = "bad" if extra or score["miss"] else "ok"
    return f"<td class='{style}'>{result}</td>"


def costs(report, name):
    s = report["summary"][name]
    v = s["worst"]

    def val(key, divisor=1e6, precision=3):
        return "—" if v[key] is None else f"{v[key] / divisor:.{precision}f}"

    return f"""<tr><th>{NAMES[name]}</th><td>{val("startup_ns", 1e6, 1)}</td>
        <td>{val("p95_step_ns")}</td><td>{val("p95_submit_to_reply_ns")}</td>
        <td>{val("p95_lag_ns")}</td><td>{val("child_peak_bytes", 2**20, 1)}</td>
        <td>{val("cpu_percent_one_core", 1, 1)}</td></tr>"""


def window_table(report):
    if "window" not in report:
        return ""
    labels = {
        "healthy_trigger": "正常流量消耗唯一窗口",
        "no_trigger": "未触发",
        "outside_event": "触发时间或类别不符",
        "missed_prior": "缺少事前扫描",
        "missed_recovery": "缺少恢复首帧",
    }
    lines = ""
    for row in report["rows"]:
        w = row["window"]
        bounds = w["bounds_ms"]
        span = f"[{bounds[0]}, {bounds[1]})" if bounds else "—"
        status = " · ".join(labels[k] for k in w["issues"]) or "符合预期"
        style = "bad" if w["issues"] else "ok"
        at = w["trigger_ms"]
        lines += f'<tr><th>{CASES[row["case"]["name"]]}</th><td>{at if at is not None else "—"}</td><td>{span}</td><td class="{style}">{status}</td></tr>'
    cfg = report["window"]
    return f"""<section><h3>现有采集配置能留下什么</h3>
    事前 {cfg["pre_ms"]} ms · 事后 {cfg["post_ms"]} ms · 策略 {report["window_sha256"][:12]}
    <table><thead><tr><th>场景</th><th>首次触发 ms</th><th>预计范围 ms</th><th>时间窗复核</th></tr></thead>
    <tbody>{lines}</tbody></table>
    <small>按 NT-013 单次触发计算。检查异常前最后一帧和恢复首帧能否同时落入窗口，未模拟缓存、磁盘及真实调度。</small></section>"""


def render(report):
    rows = report["rows"]
    cards = ""
    for name, title in NAMES.items():
        if name in report["models"]:
            title += " " + report["models"][name]["version"]
            summary = report["summary"][name]
            hits = summary["logical_hits"]
            false = summary["false_alarms"]
        else:
            hits = sum(r["rules"][name]["delay_ms"] is not None for r in rows)
            false = sum(len(r["rules"][name]["false_alarms"]) for r in rows)
        body = (
            f"<b>{hits} / {report['event_count']}</b>误报 {false} 次"
            if hits is not None
            else "<b>无效</b>请检查回执"
        )
        cards += f"<article>{title}{body}</article>"
    table = ""
    reasons = ""
    for row in rows:
        c = row["case"]
        desc = f"{1000 // c['period_ms']} Hz"
        if c["kind"]:
            desc += f" · [{c['start_ms']}, {c['end_ms']}) ms"
        cells = "".join(cell(row["rules"][k]) for k in ("fixed", "calibrated"))
        for k in ("current", "candidate"):
            cells += cell(row["models"][k]["score"])
        table += f"<tr><th>{CASES[c['name']]}<br><small>{desc}</small></th>{cells}</tr>"
    for name in ("current", "candidate"):
        s = report["summary"][name]
        issues = "、".join(REASONS[k] for k in s["issues"])
        status = f"拦截 · {issues}" if issues else "通过合成初筛"
        reasons += f"<p>{NAMES[name]}　{status}</p>"
    platform = " · ".join(report["platform"])
    mode = "按原速投递" if report["mode"] == "paced" else "无等待快检"
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>设备适配验证 · Nav2 Triage</title><style>{STYLE}
    section{{overflow:auto}}table{{width:100%;min-width:680px;font-variant-numeric:tabular-nums;border-collapse:collapse}}
    th,td{{text-align:right;padding:11px 8px;border-bottom:1px solid #edf1f5}}
    th:first-child{{text-align:left}}small{{font-weight:400}}.bad{{color:#a43c12;background:#fff3e9}}.ok{{color:#096c63}}
    .verdict{{border-left:5px solid #335d8a}}p{{margin:6px 0}}b{{color:#204b6b}}
    </style><main><header><strong>NAV2 TRIAGE　 /　 EA-008</strong><h1>设备适配验证</h1>
    合成时序 · {mode} · {platform}　<small>目标 {report["target"]}</small></header>
    <div class="grid">{cards}</div><section class="verdict"><h3>独立检测能力</h3>{reasons}
    <small>只判断能否独立覆盖本组场景。结果不计入实车样本，不改变采集器或设备上的模型。</small></section>
    <section><h3>哪些片段会漏掉</h3>
    <table><thead><tr><th>场景与注入区间</th><th>固定规则</th><th>四周期规则</th><th>当前模型</th><th>候选模型</th></tr></thead>
    <tbody>{table}</tbody></table><p>表中延迟从注入开始算到触发的输入时刻。恢复边界才触发会同时记漏报与误报。两条规则在工作站离线计算。</p>
    <small>四周期仅调整断流判据，使用场景已知的扫描周期。现场需先确认频率和事前缓存时长。启动阶段模型需要三个有效到达间隔，建议保留规则和完整启动录制。</small></section>
    {window_table(report)}
    <section><h3>进程开销 · 各场景最大值</h3>
    <table><thead><tr><th>检测器</th><th>启动 ms</th><th>计算 P95 ms</th><th>往返 P95 ms</th><th>投递偏差 P95 ms</th><th>子进程 MiB</th><th>单核 %</th></tr></thead>
    <tbody>{costs(report, "current")}{costs(report, "candidate")}</tbody></table>
    <small>往返包括排队和进程通信。单核占用合计投递进程和推理进程，短样本受系统计时精度影响。无 ROS 或驱动负载。</small></section>
    <footer>验证包 {report["package_sha256"][:16]}　·　回执 {report["receipt_sha256"][:16]}　·
    <a href="assessment.json">查看检查结果与逐场景指标</a></footer></main></html>"""

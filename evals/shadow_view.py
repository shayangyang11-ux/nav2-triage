"""Static paired evaluation with links to original incident manifests."""

from evals.retention_view import STYLE

NAMES = {"rules": "时序规则", "candidate": "轻量分类器"}
PROBES = {
    "slow_healthy": "正常低频扫描 · 每 500 ms 一帧",
    "scan_only": "扫描单独暂停 600 ms",
    "shared_pause": "扫描和里程计同时暂停 600 ms",
}
CSS = """
table{width:100%;border-collapse:collapse;white-space:nowrap;font-variant-numeric:tabular-nums}
th,td{text-align:right;padding:12px 10px;border-bottom:1px solid #e0e7ee}
th:first-child,td:first-child{text-align:left}th{color:#536879;font-size:13px}
section{overflow-x:auto}summary{cursor:pointer;padding:12px 0}
details+details{border-top:1px solid #e0e7ee}.warn{color:#a7480a}
"""


def totals(name, s):
    if s is None:
        return (
            f'<tr><td>{name}</td><td class="warn" colspan="6">旁路不可用 · 已保留规则结果</td></tr>'
        )

    def delay(kind):
        t = s["by_kind"][kind]["median_ms"]
        return f"{t:g} ms" if t is not None else "—"

    return f"""<tr><td>{name}</td><td>{s["hits"]}/{s["events"]}</td><td>{s["false_alarms"]}</td>
    <td>{delay("header_repeated")}</td><td>{delay("arrival_gap")}</td>
    <td>{s["retained"]}/{s["known_responses"]}</td><td>{s["mcap_bytes"] / 1024:.1f} KiB</td></tr>"""


def detail(row, i):
    body = []
    for key, name in NAMES.items():
        data = row[key]
        if data is None:
            body.append(f'<p class="warn">{name} · {row["fallback"]}</p>')
            continue
        links = []
        for e in data["events"]:
            kind = "冻结" if e["label"]["kind"] == "header_repeated" else "断流"
            n = e["covered_by"]
            delay = f"{e['delay_ms']} ms" if e["delay_ms"] is not None else "漏报"
            path = f"recording-{i:02d}/{key}/episode-{n + 1}/incident" if n is not None else None
            files = (
                f'<a href="{path}.json">清单</a> / <a href="{path}.mcap" download>MCAP</a>'
                if path
                else "未留证"
            )
            links.append(
                f'<div class="line"><span>{name} · {kind}</span><span>{delay}　{files}</span></div>'
            )
        body.extend(links)
    return f"""<details><summary>录制 {i:02d}　·　{row["rules"]["frames"]} 帧扫描　·　{row["odometry_frames"]} 帧里程计　·　{row["rules"]["recording_sha256"][:12]}</summary>
    {"".join(body)}</details>"""


def probe_cell(p, key):
    value = p[key]
    if value is None:
        return "未评估"
    if p["gap_ms"] is None:
        return f"{len(value['alerts'])} 次误报"
    if value["gap_delay_ms"] is not None:
        return f"{value['gap_delay_ms']} ms"
    return "恢复时或之后才报警" if value["alerts"] else "漏报"


def render(report):
    s = report["summary"]
    table = "".join(totals(name, s[k]) for k, name in NAMES.items())
    details = "".join(detail(row, i) for i, row in enumerate(report["trials"], 1))
    probes = []
    for p in report["synthetic_probes"]:
        values = [probe_cell(p, k) for k in ("rules", "calibrated", "candidate")]
        probes.append(
            f"<tr><td>{PROBES[p['name']]}</td><td>{values[0]}</td><td>{values[1]}</td><td>{values[2]}</td></tr>"
        )
    model = report["model"]["version"] or "未加载"
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>Nav2 Triage · 检测器对照</title>
    <style>{STYLE}{CSS}</style><main><header><strong>NAV2 TRIAGE　 /　 EA-003</strong>
    <h1>扫描异常的告警时机与留证结果</h1>
    走廊仿真 · 离线旁路　 /　 模型 {model}　 /　 回退 {s["fallback_recordings"]} 份
    </header><section><h3>相同输入与留存预算</h3>
    <table><thead><tr><th>检测器</th><th>命中</th><th>误报</th><th>冻结延迟</th><th>断流延迟</th><th>留证</th><th>片段总量</th></tr></thead>
    <tbody>{table}</tbody></table><p>延迟为命中事件从注入到告警的中位数。留证要求同一片段读回异常前扫描与监控响应。</p>
    <small>规则始终独立运行。模型结果仅供比较。片段缺少导航任务状态。</small></section>
    <section><h3>合成压力场景</h3><p>以下三组独立输入不计入仿真统计。低频场景没有故障。另两组均发生了扫描中断。</p>
    <table><thead><tr><th>输入</th><th>固定 400 ms</th><th>按 4 个周期配置</th><th>轻量分类器</th></tr></thead>
    <tbody>{"".join(probes)}</tbody></table><p>中断场景仅统计恢复前的首次断流告警。按周期配置的规则使用已知扫描频率。</p>
    </section><section><h3>按录制复查</h3>{details}</section>
    <footer><a href="evaluation.json">逐事件结果</a>　 /　 <a href="performance.json">本机单步耗时与 Python 内存</a>
    <p>本机开销单独测量。未在车端部署或验证。</p></footer></main></html>"""

"""Offline fleet status. No scripts, credentials, host addresses or raw ROS payloads."""

from html import escape

from evals.retention_view import STYLE

RESULTS = {
    "unreachable": "无法连接或读取失败",
    "invalid": "状态格式无效",
    "mismatch": "设备、软件包或策略与登记不符",
}
STATE = {
    "idle": "待命",
    "starting": "启动中",
    "preparing": "准备中",
    "recording": "采集中",
    "finalizing": "封存中",
    "completed": "已完成",
    "partial": "部分留存",
    "blocked": "启动受阻",
    "interrupted": "异常中断",
    "failed": "失败",
}
HEALTH = {
    "unavailable": "不可用",
    "recording": "观测中",
    "ended": "已结束",
    "degraded": "已降级",
    "stale": "心跳过期",
}


def row(item):
    title = escape(item["device_id"])
    if "view" not in item:
        return f'<section><h3>{title}</h3><p class="warn">{RESULTS[item["result"]]} · 本轮无可信状态</p></section>'
    v = item["view"]
    badge = "本机目录" if item["result"] == "local" else "远程登记一致"
    job = v["job"] or "尚未启动任务"
    warning = v["state"] in ("failed", "blocked", "interrupted", "partial") or v["advisory"] in (
        "stale",
        "degraded",
    )
    return f"""<section><div class="line"><h3>{title}</h3><small>{badge}</small></div>
    <div class="line"><strong class="{"warn" if warning else ""}">{STATE[v["state"]]}　 /　 旁路{HEALTH[v["advisory"]]}</strong>
    <span>ROS 2 {escape(v["distro"])} · {escape(v["version"])} · 模型 {escape(v["model_version"])}</span></div>
    <div class="line"><span>已写入 {v["messages"]:,} 条消息</span><span>旁路观察 {v["scans"]:,} 帧扫描</span></div>
    <details><summary>任务与部署信息</summary>
    <p>任务实例　<code>{escape(job)}</code></p><p>部署包　<code>{escape(v["package_sha256"])}</code></p>
    <p>设备策略　<code>{escape(v["policy_sha256"])}</code></p></details></section>"""


def render(snapshot, watch=False):
    rows = snapshot["devices"]
    views = [r["view"] for r in rows if "view" in r]
    counts = [
        ("设备数", len(rows)),
        ("采集中", sum(v["state"] == "recording" for v in views)),
        ("旁路降级或过期", sum(v["advisory"] in ("degraded", "stale") for v in views)),
        ("未获取可信状态", len(rows) - len(views)),
    ]
    cards = "".join(f"<article>{name}<b>{n}</b></article>" for name, n in counts)
    refresh = '<meta http-equiv="refresh" content="5">' if watch else ""
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">{refresh}
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>Nav2 Triage · 设备状态</title>
    <style>{STYLE}code{{overflow-wrap:anywhere}}summary{{cursor:pointer}}.warn{{color:#b54708}}
    header h1,section h3{{overflow-wrap:anywhere}}.line{{gap:10px}}details{{margin-top:12px}}</style>
    <main><header><strong>NAV2 TRIAGE　 /　 EA-006</strong><h1>采集设备状态</h1>
    最近一次检查　{escape(snapshot["checked_at"])}　 /　 <a href="fleet.json">查看状态记录</a></header>
    <div class="grid">{cards}</div>{"".join(row(r) for r in rows)}
    <footer>显示最近一次任务。状态页只读。检查时间停止更新时请勿据此判断设备仍在线。</footer></main></html>"""

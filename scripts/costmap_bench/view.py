"""Self-contained HTML for reviewing the offline evidence, with no scripts or assets."""
# ruff: noqa: RUF001 -- Chinese punctuation in the report.

import json
from html import escape

from .protocol import ARMS, REPEATS

LABEL = {
    "before": "修复前",
    "after": "上游修复",
    "grid_only": "只修显示地图",
    "full_only": "始终发全图",
}
OUTCOME = {
    "ok": "完整通过",
    "missing_both": "两路底图均缺失",
    "missing_raw": "缺少原始底图",
    "full_instead_of_delta": "全图替代增量",
    "inconclusive": "无法判定",
    "bad_initial": "底图异常",
    "bad_delta": "增量异常",
    "recovery_failed": "尺寸变化后未恢复",
}
STYLE = """
*{box-sizing:border-box}body{margin:0;background:#f4f6fa;color:#172940;
font:15px/1.7 system-ui,"Microsoft YaHei",sans-serif}
main{max-width:1010px;margin:auto;padding:4vw 20px 64px}
header{background:#112b42;color:white;border-radius:16px;padding:30px}
small{letter-spacing:.13em;color:#89dfd5;font-weight:bold}
h1{margin:.4em 0;font-size:clamp(22px,4vw,32px)}h2{font-size:19px;margin-top:32px}
section,details{background:white;border:1px solid #dae1ea;border-radius:12px;overflow:auto}
table{border-collapse:collapse;text-align:left;width:100%;white-space:nowrap}
th,td{padding:12px 16px;border-bottom:1px solid #e4e8f0}th{background:#eef2f7}
summary{padding:12px 16px;cursor:pointer}summary:hover{background:#edf6f5}
details{margin:8px 0}pre{margin:0;padding:18px;background:#edf2f8;overflow:auto}
.good{color:#086450;background:#def5ed}.bad{color:#903913;background:#ffebdd}
span{padding:4px 10px;border-radius:7px;font-weight:bold}footer{overflow-wrap:anywhere;color:#51617a}
"""


def mark(text, ok):
    return f'<span class="{"good" if ok else "bad"}">{text}</span>'


def render(review, trials):
    matrix = []
    details = []
    for arm in ARMS:
        rows = [r for r in review["trials"] if r["arm"] == arm]
        cells = []
        for mode in ("early", "late"):
            group = [r for r in rows if r["mode"] == mode]
            n = sum(r["outcome"] == "ok" for r in group)
            cells.append(f"<td>{n} / {REPEATS}</td>")
        failures = sorted({OUTCOME[r["outcome"]] for r in rows if r["outcome"] != "ok"})
        label = "、".join(failures) if failures else OUTCOME["ok"]
        matrix.append(
            f"<tr><td>{LABEL[arm]}</td>{''.join(cells)}<td>{mark(label, not failures)}</td></tr>"
        )
    for row, trial in zip(review["trials"], trials, strict=True):
        title = f"{LABEL[row['arm']]} · 第 {row['repeat'] + 1} 轮 · "
        title += "提前订阅" if row["mode"] == "early" else "迟到订阅"
        outcome = mark(OUTCOME[row["outcome"]], row["outcome"] == "ok")
        lines = []
        for event in trial.get("events") or []:
            if isinstance(event, dict) and "phase" in event:
                lines.append(json.dumps(event, ensure_ascii=False))
            else:
                lines.append("订阅匹配  " + json.dumps(event, ensure_ascii=False))
        if "error" in trial:
            lines.append(str(trial["error"]))
        body = escape("\n".join(lines))
        details.append(
            f"<details><summary>{title}　{outcome} · ROS 域 {row['domain']}</summary>"
            f"<pre>{body}</pre></details>"
        )
    status = "符合预期" if review["passed"] else "未通过"
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>K7 · 代价地图订阅顺序回归</title><style>{STYLE}</style>
<main><header><small>NAV2 TRIAGE　 /　 P3-B　 /　 K7</small>
<h1>提前订阅会掩盖底图丢失吗？</h1>
实验{status}　·　{len(trials)} 次独立启动　·　{review["inconclusive"]} 次无法判定</header>
<h2>修复验收</h2><p>每次启动都检查显示与原始两路底图、单格增量、尺寸变化后的新底图。
表中为全部检查通过的次数。两种错误修复用于检验实验能否拦截回归。</p>
<section><table><thead><tr><th>发布实现</th><th>提前订阅</th><th>迟到订阅</th><th>行为判定</th></tr></thead>
<tbody>{"".join(matrix)}</tbody></table></section>
<h2>逐次取证</h2><p>展开核对发布前后的匹配数、观测窗口与栅格数据。initial 表示首次发布，
delta 表示单格变化，resize 表示尺寸变化。每条样本依次为通道、坐标系、起点 x 和 y、宽、高、栅格值。
迟到组先发布，再匹配读者，首次发布下的样本为该次发布对应的历史回放。</p>
{"".join(details)}
<footer>ROS 2 Jazzy · Fast DDS · 组件级实验，不代表实车复现或 Agent 胜率。<br>
采集清单 SHA-256　{review["capture"]}</footer></main></html>"""

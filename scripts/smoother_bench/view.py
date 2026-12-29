# ruff: noqa: RUF001
"""Standalone review for local use. All labels and link targets are fixed."""

LABELS = {"parent": "修复前", "default": "修复后 · 默认关闭", "enabled": "修复后 · 显式开启"}


def render(report, charts):
    cards = []
    for name, label in LABELS.items():
        row = report["arms"][name]
        color = "#146653" if row["passed"] else "#ac3424"
        state = "符合预期" if row["passed"] else "需复查"
        ticks = "".join(
            f'<path stroke="#d9e1e7" d="M45 {y}h900"/><text x="6" y="{y + 4}">{v}</text>'
            for y, v in ((15, 50), (55, 25), (95, 0))
        )
        points = " ".join(f"{45 + x * 0.30:.2f},{95 - y * 1.6:.2f}" for x, y in charts[name])
        cards.append(f"""<section>
        <h2>{label} <small style="color:{color}">{state}</small></h2>
        <div>输入 {row["inputs"]} 帧　输出 {row["outputs"]} 帧
        相邻同戳 <b>{row["same_stamp"]}</b> 对　其中速度改变 <b>{row["changed"]}</b> 对</div>
        <svg viewBox="0 0 970 122" role="img" aria-label="各帧录制时间减去消息头时间，单位毫秒">
        {ticks}<polyline stroke="{color}" stroke-width="1.8" points="{points}" fill="none"/>
        <text x="45" y="117">0 s</text><text x="340" y="117">1 s</text>
        <text x="640" y="117">2 s</text><text x="930" y="117">3 s</text></svg>
        <footer>最大时间差 {row["max_age_ns"] / 1e6:.2f} ms　最大输出间隔 {row["max_gap_ns"] / 1e6:.2f} ms
       　<a href="{name}/manifest.json">工单清单</a>　<a href="{name}/motion.mcap">原始录制</a></footer></section>""")
    title = "三组均符合预期" if report["passed"] else "对照未通过"
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Nav2 Triage · #5857 时间戳回归</title>
    <style>body{{max-width:960px;margin:32px auto;padding:0 18px;background:#f2f5f7;color:#152e42;font:16px/1.6 system-ui}}
    section{{padding:18px 24px;margin:16px 0;background:white;border:1px solid #dae2e8;border-radius:12px}}
    h2{{margin:0 0 8px;font-size:20px}}small{{float:right}}svg{{width:100%;margin-top:8px;fill:#486076;font:14px monospace}}
    a{{color:#075993}}footer{{font-size:14px;color:#42576a}}b{{font:600 22px monospace}}</style>
    <main>Nav2 Triage　/　ROS 2 Jazzy　/　#5857
    <h1>速度平滑器时间戳 · {title}</h1>
    <p>20 Hz 阶跃输入，50 Hz 开环平滑。纵轴为录制时刻减去消息头时间（ms），横轴为相对首条指令的时间。
    这项差值受时间戳策略影响，不能直接解释为传输延迟。</p>
    {"".join(cards)}
    <p>仅覆盖平滑器输入和输出。未录制底盘反馈，无法判断机器人是否停车。
    <a href="capture.json">编译与参数回执</a>　<a href="review.json">逐组复核结果</a></p></main></html>"""

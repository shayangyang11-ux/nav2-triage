# ruff: noqa: RUF001
"""Evidence for the reviewer. Links are fixed by the local upstream manifest."""

from evals.nav2_view import BASE, CSS
from evals.retention_view import STYLE
from evals.value_view import LAYOUT, _source


def _trace(trace):
    witness = ""
    if example := trace["example"]:
        n = example["second"]
        before, after = example["before"], example["after"]
        witness = f"""<aside>第 {n - 1}、{n} 帧的时间戳同为 {example["stamp_ns"]} ns。
        <p>线速度 x　{before[0]:.6f} → {after[0]:.6f} m/s<br>
        线速度 y　{before[1]:.6f} → {after[1]:.6f} m/s<br>
        角速度 z　{before[5]:.6f} → {after[5]:.6f} rad/s</p>
        按时间戳去重会丢失变化。需要上游输入和接收时刻才能区分重复发送、重采样和实际延迟。</aside>"""
    return f"""<section><h2>同一时间戳是否代表同一条速度指令？</h2>
    <p><a href="{trace["url"]}">#5857 仿真输出附件</a> 共 {trace["frames"]} 帧，
    {trace["distinct_stamps"]} 个不同时间戳。相邻消息有 {trace["equal_pairs"]} 对同戳，
    其中 {trace["changed_velocity_pairs"]} 对的速度分量不同。时间倒退 {trace["reversed_pairs"]} 次。</p>
    {witness}<p class="sub">按文件顺序从 1 编号，直接比较六个速度分量。此处没有里程计或实车停顿标签。</p></section>"""


def render(report):
    source = report["source"]
    links = "".join(
        f'<tr><td><a href="{BASE}/issues/{c["issue"]}">{c["title"]}</a></td>'
        f'<td><a href="{BASE}/pull/{c["pull"]}">#{c["pull"]}</a></td>'
        f'<td><a href="{BASE}/commit/{c["fix"]}">{c["fix"][:10]}</a></td></tr>'
        for c in source["cases"]
    )
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Nav2 Triage · 上游工单复核</title><style>{STYLE}{CSS}{LAYOUT}</style><main>
    <header><small>NAV2 TRIAGE　/　P2-D　/　VELOCITY SMOOTHER</small>
    <h1>从速度异常追到上游改动</h1>
    <p>沿用 P2-C 的选文件与定位策略。每例限定七个候选文件，四例的目标文件相同。
    策略只读改写的症状、目录和修复前片段，原始附件单独复核。</p></header>
    {_trace(report["trace"])}
    {_source(source)}
    <section><h2>上游依据与排除项</h2>
    <div class="scroll" tabindex="0"><table><thead><tr><th>工单</th><th>已合并改动</th>
    <th>修复提交</th></tr></thead><tbody>{links}</tbody></table></div>
    <p>倒车工单 #3526 关闭了速度比例缩放。修复同时改动了两个函数，评分只采纳启用路径
    <code>applyConstraints</code> 的第 205、206 行。未执行的比例缩放分支不计入命中。</p>
    <p><a href="{BASE}/issues/4863">#4863</a> 有多机时差警告和配置，缺少已核对的修复。
    保留为待核实工单，不参与位置评分。</p>
    <p>锚点来自修复提交的父版本。与报告人的部署版本可能不同。已知历史改动，人工选择样本；
    相邻行命中不能证明根因。独立实车根因样本为零，误归因率和人工复核时间没有测量。</p></section>
    <footer><a href="tickets.json">查看逐案证据、上下文摘要与耗用</a></footer></main></html>""".encode()

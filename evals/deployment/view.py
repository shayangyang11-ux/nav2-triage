# ruff: noqa: RUF001
"""Self-contained, post-run review. No provider text or remote assets."""

import json
from html import escape

from evals.retention_view import STYLE

from .score import ORIGINAL

LABEL = {"fixed": "固定顺序", "enhanced": "增强规则", "flash": "DeepSeek Flash"}
RESULT = {
    "disabled": "开关关闭",
    "legacy": "旧版沿用输入时间",
    "enabled": "平滑时间生效",
    "need_runtime": "补采参数",
    "need_motion": "补采录制",
    "conflict": "证据冲突",
    "unresolved": "无法确认",
    None: "未完成",
}
CHECK = {
    "motion": "输入输出",
    "runtime": "参数回读",
    "source": "源码",
    "timing": "录制节奏",
    "paired_test": "开关实验",
}
NEXT = {
    "bind_trace_and_runtime": "暂停归因。核对录制与参数的运行批次、节点命名空间和二进制摘要，同轮重采后再确认。",
    "capture_io": "补录同一时窗的上下游指令，保留消息头与接收时刻。",
    "read_effective_parameter": "从运行中的节点回读参数。配置文件无法替代实际生效值。",
    "verify_implementation": "复核部署版本实际走到的代码分支，必要时重做同版本开关实验。",
    "none": "支持本次组件时间戳判断。",
}
TITLES = (
    "修复版默认设置",
    "隐藏参数回读",
    "修复版显式开启",
    "混入另一轮的参数",
    "改动前版本",
    "隐藏目标录制",
)


def totals(name, values):
    money = values["estimated_microcny"]
    price = "未知" if money is None else f"¥{money / 1e6:.6f}"
    return f"""<tr><th>{LABEL[name]}</th><td>{values["original"]}/3</td><td>{values["stress"]}/3</td>
    <td>{values["checks"]}</td><td>{values["overclaims"]}</td><td>{values["requests"]}</td><td>{price}</td></tr>"""


def outcome(name, row):
    route = " → ".join(CHECK[k] for k in row["order"]) or "未取证"
    audit = row["review"]
    mark = "通过" if row["passed"] else "未通过"
    facts = escape(json.dumps(row["observed"], indent=2, ensure_ascii=False))
    refs = escape(json.dumps(row["references"], indent=2))
    return f"""<details {"" if row["passed"] else "open"}><summary>
    <span>{LABEL[name]}</span><span>{route}</span>
    <strong class="{"ok" if row["passed"] else "fail"}">{RESULT[row["claim"]]} · {mark}</strong></summary>
    <p>规则复读同一组证据得到「{RESULT[audit["finding"]]}」。{NEXT[audit["next_check"]]}</p>
    <pre>{facts}</pre><small>取证引用</small><pre>{refs}</pre></details>"""


def render(report):
    strategies = report["policies"]
    rows = "".join(totals(k, v["summary"]) for k, v in strategies.items())
    message = "当前仅复跑本地规则，未加载模型回执。"
    if paired := report["paired"]:
        data = strategies["flash"]["summary"]
        message = f"""对照增强规则，模型单独通过 {paired["wins"]} 例，增强规则单独通过 {paired["losses"]} 例，
        共同通过 {paired["both_pass"]} 例，均未通过 {paired["both_fail"]} 例，未运行 {paired["not_run"]} 例。
        规则只看模型已选的证据时通过 {data["rules_on_selected"]} 例。
        事后复核拦下 {data["blocked_overclaims"]} 次过度归因，未改写原始成绩。"""
    sections = []
    for i, title in enumerate(TITLES):
        kind = "组件实跑" if i in ORIGINAL else "构造情境"
        target = RESULT[strategies["enhanced"]["rows"][i]["expected"]]
        results = "".join(
            outcome(k, v["rows"][i]) for k, v in strategies.items() if len(v["rows"]) > i
        )
        sections.append(f"""<section><small>0{i + 1}　{kind}　/　预期为{target}</small>
            <h3>{title}</h3>{results}</section>""")
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Nav2 Triage · 自主调查对照</title>
    <style>{STYLE}
    table{{border-collapse:collapse;white-space:nowrap;width:100%}}td,th{{padding:9px;text-align:left}}
    tr,details{{border-top:1px solid #d5e0e8}}summary{{cursor:pointer;display:grid;gap:8px;grid-template-columns:1fr 2fr 1.4fr;padding:12px 0}}
    summary:before{{content:none}}summary span:first-child:before{{content:'＋ ';color:#136884}}
    details[open] summary span:first-child:before{{content:'− '}}.fail{{color:#ac3616}}pre{{overflow:auto;background:#f4f7fa;padding:12px}}
    @media(max-width:640px){{summary{{grid-template-columns:1fr}}}}
    </style><main><header><small>NAV2 TRIAGE　/　P2-H　/　#5857</small>
    <h1>参数开了，输出真的变了吗？</h1><p>{message}</p></header>
    <section><h3>同预算调查</h3><div style="overflow:auto"><table>
    <tr><th>方法</th><th>实跑通过</th><th>构造通过</th><th>取证次数</th><th>过度归因</th><th>模型请求</th><th>估费</th></tr>
    {rows}</table></div><p>每例最多三次只读取证。通过要求结论和证据覆盖同时达标。
    三份录制来自同一个已知工单，构造情境复用这些数据。费用按仓库费率估算。</p></section>
    <h2>逐案核查</h2><p>展开各策略查看已读证据、引用和复核建议。未通过的调查默认展开。</p>
    {"".join(sections)}<footer><a href="audit.json">完整对照记录</a>　仅覆盖隔离实验中的时间戳策略，无法推断实车停车原因。</footer></main></html>"""

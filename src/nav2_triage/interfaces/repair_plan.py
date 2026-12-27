"""Source planning presentation for the offline review report."""

# ruff: noqa: RUF001 -- Chinese punctuation in localized reports.

from html import escape

from nav2_triage.application.repair_plan import RepairPlan

_GAPS = {
    "no_publisher": "所选文件中没有匹配的扫描发布者。请核对话题重映射和发布节点所在文件。",
    "ambiguous_publisher": "存在多个匹配的发布者。请用事发时的节点图核实来源。",
    "unresolved_declaration": "有发布声明无法静态解析。请核对消息类型、动态话题和命名空间。",
    "unresolved_flow": "无法确认同一消息的时间戳写入与发布路径。请检查分支、别名和辅助函数。",
}


def lines(plan: RepairPlan) -> list[str]:
    if not plan.index or not plan.trace:
        return ["暂停源码规划", "上游复核未给出可验证的修复候选，未读取所选源码。"]
    if plan.status == "planner_failed":
        return ["规划未通过核验", f"Harness 已终止本轮，原因是 {plan.trace.reason}。"]
    if not plan.target:
        return [
            "需要补充发布链证据",
            _GAPS[plan.index.finding],
            f"已匹配 {plan.index.matching_publishers} 个发布者，另有 {plan.index.unresolved_declarations} 处未解析。",
        ]
    site = plan.target.site
    return [
        f"{site.file.path} · L{site.stamp_line}",
        f"{site.node}　→　{site.topic}　·　{site.message_type}",
        f"L{site.publisher_line} 创建发布者，{site.symbol} 在 L{site.stamp_line} 将 self.{site.member} 写入帧头，L{site.publish_line} 发布同一消息。",
        "先核对上游逐帧采集时间与时钟。若确认该成员复用了旧时间戳，仅在隔离副本中验证保留原始采集时间。禁止以当前时间覆盖帧头或放宽超时。",
        "复现原停车并对同一输入验证恢复，再检查正常、断流、过期帧和障碍物场景。任一检查失败就丢弃隔离变更。",
        "仅覆盖所选文件中的静态声明。仍需核实部署版本、话题重映射和实际发布者。",
    ]


def summary(plan: RepairPlan) -> str:
    title, *body = lines(plan)
    details = ""
    if plan.trace and plan.index:
        rows = "".join(
            f"<li>{escape(f.path)}<code>{f.sha256}</code></li>" for f in plan.index.files
        )
        steps = "".join(
            f"<li>{escape(r.tool)}　·　{r.result.status}</li>" for r in plan.trace.receipts
        )
        line = f"<code>赋值行 SHA-256　{plan.target.site.line_sha256}</code>" if plan.target else ""
        details = f"""<details><summary>查看源码范围和工具记录 · {len(plan.trace.receipts)} 次</summary>
        <code>Git　{plan.index.commit}</code><ul>{rows}</ul>{line}<ol>{steps}</ol></details>"""
    return f"""<section class="revision"><b>修改规划　/　离线复核</b>
    <h2>{escape(title)}</h2>{"".join(f"<p>{escape(s)}</p>" for s in body)}
    {details}<small>未执行源码，未生成或应用补丁。</small></section>"""

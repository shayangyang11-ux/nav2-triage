"""Human-readable evidence, without publishing deployment identifiers."""

from .inquiry import FINDINGS

TITLES = {
    "traffic": "消息计数",
    "driver": "驱动",
    "controller": "控制器",
    "smoother": "平滑器",
    "supervisor": "生命周期",
}


def detail(row):
    if row["status"] != "completed":
        return ["调查未完成。"]
    seen = row["observed"]
    lines = [
        FINDINGS[row["claim"]],
        "",
        "取证顺序　" + " → ".join(TITLES[k] for k in row["order"]),
        "",
        "| 材料 | 工具返回 | 证据摘要 |",
        "|---|---|---|",
    ]
    for name in row["order"]:
        values = " · ".join(f"{k}={v}" for k, v in seen[name].items()) or "缺失"
        lines.append(f"| {TITLES[name]} | {values} | `{row['references'][name][:12]}` |")
    return lines


def render(result):
    lines = ["# 速度指令送达调查", ""]
    if "policies" not in result:
        lines += detail(result)
    else:
        lines += [
            f"Jazzy · nav2_velocity_smoother {result['packages']['nav2_velocity_smoother']} · 控制端和驱动端为测试节点。",
            "",
            "| 方法 | 隔离运行通过 | 交接检查通过 | 隔离运行取证 | 多余读取 | 过度归因 |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for key, label in (("fixed", "固定全读"), ("adaptive", "增强规则")):
            p = result["policies"][key]
            lines.append(
                f"| {label} | {p['lab_passed']}/14 | {p['handoff_passed']}/2 | {p['lab_reads']} | {p['lab_extra']} | {p['overclaims']} |"
            )
        lines += [
            "",
            "同一组 7 种配置各运行两轮。交接检查由实测资料改造。仅比较离线取证策略。未调用大模型或测量人工工时。",
            "",
            "| 编号 | 发送 / 平滑 / 驱动 | 规则读取 | 判断及下一步 | 验收 |",
            "|---|---:|---|---|",
        ]
        for name, row in result["policies"]["adaptive"]["rows"].items():
            t = row["observed"].get("traffic")
            counts = " / ".join(t[k] for k in ("sent", "filtered", "received")) if t else "缺失"
            finding = FINDINGS.get(row["claim"], "未完成")
            lines.append(
                f"| {name} | {counts} | {len(row['order'])} | {finding} | {'通过' if row['passed'] else '复核'} |"
            )
        for name, row in result["policies"]["adaptive"]["rows"].items():
            lines += ["", f"## {name}", "", *detail(row)]
    lines += [
        "",
        "发送计数为测试端发布调用。平滑和驱动计数为窗口内收到的正向速度消息。送达不证明底盘产生运动。",
    ]
    return ("\n".join(lines) + "\n").encode()

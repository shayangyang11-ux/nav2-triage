"""Compile regression witnesses from validated rows, never from model text."""

from .inputs import validate

LABELS = {
    "explicit": "显式指定正向减速",
    "inherited": "两侧减速都省略",
    "hold": "到达目标后漂移",
    "cross": "行进中越过目标",
}
NAMES = {
    "enhanced": "增强规则",
    "agent": "Agent",
    "reference": "穷举参考",
    "continuation": "规则第 5 至 8 条",
}


def witnesses(result):
    # One per condition per strategy. A common row appears only once in C++.
    seen = set()
    for name, plan in result["strategies"].items():
        for index in plan["first"].values():
            trial = plan["trials"][index - 1]
            key = tuple(trial["row"])
            if key not in seen:
                seen.add(key)
                yield name, trial
    for trial in result["reference"]:
        if tuple(trial["row"]) not in seen:
            yield "reference", trial


def regression(case, result):
    lines = [
        "// Generated from independently verified inputs. See report.json for revisions.",
        "#include <control_toolbox/rate_limiter.hpp>",
        "#include <gtest/gtest.h>",
        "#include <limits>",
        "",
        "using Limiter = control_toolbox::RateLimiter<double>;",
    ]
    for name, trial in witnesses(result):
        row = trial["row"]
        validate(case, [row])
        condition = trial["condition"]
        lines += [
            "",
            f"TEST(Discovery{case.title()}, {name.title()}{condition.title()}) {{",
            "  const double off = std::numeric_limits<double>::quiet_NaN();",
        ]
        if case == "axis":
            prev, target, c, d, e, f = row
            assert not f
            args = f"off, off, {-c}, {d}, {-e or 'off'}"
            lines += [
                f"  Limiter implicit({args}, off);",
                f"  Limiter specified({args}, {e or c});",
                f"  double actual = {target}, control = {target};",
                f"  implicit.limit_first_derivative(actual, {prev}, 0.25);",
                f"  specified.limit_first_derivative(control, {prev}, 0.25);",
                f"  EXPECT_DOUBLE_EQ(control, {trial['after'][1]});",
                "  EXPECT_DOUBLE_EQ(actual, control);",
            ]
        else:
            older, prev, target, j = row
            lines += [
                f"  Limiter limiter(off, off, off, off, off, off, {-j}, {j});",
                f"  double actual = {target}, control = {target};",
                f"  limiter.limit_second_derivative(actual, {prev}, {older}, 0.25);",
                f"  limiter.limit_second_derivative(control, {prev}, {prev}, 0.25);",
            ]
            for value in ("control", "actual"):
                lines += [
                    f"  EXPECT_GE({value}, {min(prev, target)});",
                    f"  EXPECT_LE({value}, {max(prev, target)});",
                ]
        lines.append("}")
    return ("\n".join(lines) + "\n").encode()


def markdown(report):
    lines = [
        "# P3-E · 限速组件回归调查",
        "",
        "主对照每种策略每例最多 4 组输入。另比较 8 组输入的总预算。数值列依次为实验值和单变量对照值。穷举参考不计入策略成绩。",
        "",
    ]
    if report["plans"] is None:
        lines += ["本报告未加载模型回执。不能据此评估 Agent。", ""]
    else:
        plans = report["plans"].values()
        lines += [
            f"模型请求 {sum(p['calls'] for p in plans)} 次。按项目费率约 ¥{sum(p['usage']['cost_microcny'] for p in plans) / 1e6:.6f}。",
            "",
        ]
    for case, result in report["cases"].items():
        title = "反向减速" if case == "axis" else "目标速度漂移"
        pull = report["sources"][case]["pull"]
        lines += [
            f"## {title} · [#{pull}](https://github.com/ros-controls/control_toolbox/pull/{pull})",
            "",
            f"[下载回归测试]({case}.cpp) · 共 {result['total']} 组输入。",
            "",
            "| 测试通过数 | 旧测试 | 新测试 |",
            "|---|---:|---:|",
        ]
        for version, label in (("before", "旧实现"), ("after", "修复实现")):
            suites = result["tests"][version]
            cells = [f"{sum(suites[k].values())}/{len(suites[k])}" for k in ("before", "after")]
            lines.append(f"| {label} | {cells[0]} | {cells[1]} |")
        seeds = result["rule_seeds"]
        agent = result["strategies"].get("agent")
        if agent is not None:
            if agent.get("unavailable"):
                lines += [
                    "",
                    f"**Agent 未交付** · `{agent['unavailable']}`。没有可执行输入。组合方案只用了规则前 4 条。",
                ]
            else:
                rows = [t["row"] for t in agent["trials"]]
                width = 2 if case == "axis" else 3
                histories = {tuple(row[:width]) for row in rows}
                lines += [
                    "",
                    f"Agent 提交 {len(rows)} 条输入。历史速度与目标速度共有 {len(histories)} 种组合。",
                ]
        lines += [
            "",
            "| 触发条件 | 网格命中 | 规则命中批次 | 首次命中序号 |",
            "|---|---:|---:|---|",
        ]
        for key, n in result["triggers"].items():
            hits = " · ".join(
                f"{NAMES[name]} {'未交付' if p.get('unavailable') else p['first'].get(key, '未命中')}"
                for name, p in result["strategies"].items()
            )
            lines.append(f"| {LABELS[key]} | {n} | {seeds[key]}/{seeds['total']} | {hits} |")
        paired = result["paired"]
        rule_names = "、".join(LABELS[k] for k in paired["rules_only"]) or "无"
        lines += [
            "",
            f"**同预算复核**　规则选 8 条命中「{rule_names}」。更换候选池后有 {paired['rules_any']}/{seeds['total']} 批检出至少一种条件。",
        ]
        if paired["hybrid"] is not None:
            hybrid_names = "、".join(LABELS[k] for k in paired["hybrid"]) or "无"
            outcomes = paired["outcomes"]
            lines += [
                "",
                f"组合方案命中「{hybrid_names}」。按本轮交付结果与 8 条规则比较。",
                f"覆盖严格增加 {outcomes['gain']} 批 · 相同 {outcomes['same']} 批 · 严格减少 {outcomes['loss']} 批 · 各有遗漏 {outcomes['tradeoff']} 批。",
            ]
        lines += [
            "",
            "| 来源 | 输入 | 旧版 / 对照 | 修复版 / 对照 | 条件 |",
            "|---|---|---|---|---|",
        ]
        strategies = dict(
            result["strategies"],
            continuation={"trials": paired["continuation"]},
            reference={"trials": result["reference"]},
        )
        for name, plan in strategies.items():
            for t in plan["trials"]:
                lines.append(
                    f"| {NAMES[name]} | {t['row']} | {t['before'][0]} / {t['before'][1]} | {t['after'][0]} / {t['after'][1]} | {LABELS.get(t['condition'], '—')} |"
                )
        lines.append("")
    lines.append(
        "仅验证两个历史版本的单步函数行为。修复后的原测试失败可能来自语义变化。未验证整车轨迹可达性。"
    )
    return ("\n".join(lines) + "\n").encode()

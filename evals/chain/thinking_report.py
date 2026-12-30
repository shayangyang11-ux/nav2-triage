"""Grade claims and named evidence separately with the frozen P3-F benchmark."""

from statistics import median

from .audit import EXPECTED, grade
from .inquiry import Rules, investigate
from .session import Session, review
from .thinking import cases, replay

NAMES = {"enabled": "Flash 思考开启", "disabled": "Flash 思考关闭", "rules": "增强规则"}


def measure(snapshot, arm, turn=None):
    if turn is None:
        policy = Rules(fixed=True)
    elif turn.answer is None:
        return dict(
            status=turn.status,
            claim=None,
            evidence=[],
            correct=False,
            passed=False,
            reviewed=None,
            overclaim=False,
            missing=sorted(EXPECTED[arm][1]),
        )
    else:
        sequence = iter((*turn.answer.evidence, turn.answer.claim))
        policy = Session(lambda _: next(sequence))
    row = grade(investigate(snapshot, policy), arm)
    if row["status"] != "completed":
        raise ValueError("Could not replay decision")
    return dict(
        status="ok",
        claim=row["claim"],
        evidence=row["order"],
        correct=row["claim"] == EXPECTED[arm][0],
        passed=row["passed"],
        overclaim=row["overclaim"],
        reviewed=review(row),
        missing=sorted(EXPECTED[arm][1] - set(row["references"])),
    )


def compare(folder, scope):
    turns = replay(folder, scope)
    fixtures = cases()
    groups = {"rules": {}, "enabled": {}}
    if scope == "paired":
        groups["disabled"] = {}
    for (case, mode), turn in turns.items():
        arm, snapshot = fixtures[case]
        if case not in groups["rules"]:
            groups["rules"][case] = measure(snapshot, arm)
        groups[mode][case] = measure(snapshot, arm, turn)
    summary = {}
    for mode, rows in groups.items():
        meter = [t for (_, k), t in turns.items() if k == mode]
        summary[mode] = dict(
            total=len(rows),
            correct=sum(r["correct"] for r in rows.values()),
            passed=sum(r["passed"] for r in rows.values()),
            overclaims=sum(r["overclaim"] for r in rows.values()),
            undelivered=sum(r["status"] != "ok" for r in rows.values()),
            reasoning_observed=sum(t.reasoning_present or bool(t.reasoning_tokens) for t in meter),
            median_ms=median(t.elapsed_ms for t in meter) if meter else None,
            input_tokens=sum(t.input_tokens for t in meter),
            output_tokens=sum(t.output_tokens for t in meter),
            cost_microcny=sum(2 * t.input_tokens + 8 * t.output_tokens for t in meter),
        )
    return dict(
        scope=scope,
        summary=summary,
        rows=groups,
        calls={
            f"{case}-{mode}": turn.model_dump(mode="json") for (case, mode), turn in turns.items()
        },
    )


def render(report):
    lines = [
        "# P3-G · 思考模式与速度链路判断",
        "",
        "同一案例的输入包含全部五项证据槽位。只对比判断和引用。通过要求结论正确且引用满足 P3-F 的预设条件。",
        "",
        "| 策略 | 结论正确 | 含证据通过 | 过度归因 | 未交付 | 观察到推理标记 | 请求耗时中位数 | 估算费用 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for mode, s in report["summary"].items():
        n = s["total"]
        latency = f"{s['median_ms'] / 1000:.2f} s" if mode != "rules" else "—"
        flags = f"{s['reasoning_observed']}/{n}" if mode != "rules" else "—"
        lines.append(
            f"| {NAMES[mode]} | {s['correct']}/{n} | {s['passed']}/{n} | {s['overclaims']} | {s['undelivered']} | {flags} | {latency} | ¥{s['cost_microcny'] / 1e6:.6f} |"
        )
    if report["scope"] == "single":
        lines += ["", "只运行一例开启思考的请求。没有关闭组。"]
    else:
        a, b = (report["rows"][k] for k in ("enabled", "disabled"))
        win = sum(a[k]["passed"] and not b[k]["passed"] for k in a)
        lost = sum(b[k]["passed"] and not a[k]["passed"] for k in a)
        lines += [
            "",
            f"仅开启通过 {win} 例 · 仅关闭通过 {lost} 例 · 通过状态相同 {len(a) - win - lost} 例。",
        ]
    lines += [
        "",
        "| 情境 | 策略 | 原始结论或状态 | 未引用的必要材料 | 复核后 | 验收 |",
        "|---|---|---|---|---|---|",
    ]
    for case in report["rows"]["rules"]:
        for mode, rows in report["rows"].items():
            row = rows[case]
            lines.append(
                f"| {case} | {NAMES[mode]} | {row['claim'] or row['status']} | {', '.join(row['missing']) or '—'} | {row['reviewed'] or '—'} | {'通过' if row['passed'] else '未通过'} |"
            )
    lines += [
        "",
        "a0 至 g0 各取一种配置的第一轮。missing 和 mixed 为交接材料干预。每种模式每例至多一次请求。推理标记仅统计响应存在相应字段内容或正数推理用量。按项目高峰未命中费率估算。复核结果不回填模型成绩。",
    ]
    return ("\n".join(lines) + "\n").encode()

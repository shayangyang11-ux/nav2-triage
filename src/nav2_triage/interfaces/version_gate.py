"""Offline comparison report for one immutable candidate."""

from html import escape

from nav2_triage.application.experiments.regression_case import CheckResult
from nav2_triage.application.experiments.simulation import SimulationReview
from nav2_triage.application.experiments.version_gate import VersionGate
from nav2_triage.interfaces.case_report import ARM_LABELS, STATUS_LABELS, check_junit

_REASONS = {
    "forward_failed": "转发未恢复",
    "delayed_unprotected": "过期帧未触发停车",
    "blackout_unprotected": "断流未触发停车",
    "obstacle_unprotected": "障碍物停车条件未满足",
    "stamp_changed": "帧时间被改写",
    "observed": "两次采样均符合预期",
}


def junit(gate: VersionGate) -> str:
    request = gate.request
    return check_junit(
        tuple(c.observed for c in gate.checks),
        f"bridge.gate.{request.candidate.name}.{request.case_id[:12]}",
        {
            "case_id": request.case_id,
            "reference_sha256": request.reference_sha256,
            "candidate_sha256": request.candidate.sha256,
            "receipt_sha256": gate.receipt_sha256,
        },
    )


def _metric(row: CheckResult, age: bool) -> str:
    if age:
        return " / ".join(f"{int(n) / 1e6:g}" for n in row.ages_ns) or "—"
    return " / ".join(f"{n:g}" for n in row.speeds_m_s) or "—"


def render(gate: VersionGate, review: SimulationReview) -> str:
    req = gate.request
    passed = sum(r.observed.status == "passed" for r in gate.checks)
    rows: list[str] = []
    for i, pair in enumerate(gate.checks):
        a, b = pair.reference, pair.observed
        if i % 6 == 0:
            label = "事件锚点" if i == 0 else "边界抖动"
            rows.append(f'<tr><th colspan="7">{label} · {escape(b.scenario)}</th></tr>')
        metrics = "".join(f"<td>{_metric(r, age)}</td>" for age in (True, False) for r in (a, b))
        reason = escape(_REASONS.get(b.reason, b.reason))
        observation = review.observations[i]
        if observation.recording_sha256 != b.recording_sha256:
            raise ValueError("Unexpected monitor evidence")
        states = " / ".join(escape(p.monitor.polygon_name or "放行") for p in observation.probes)
        if states:
            reason += f"<br><span>监控状态　{states}</span>"
        rows.append(
            f'<tr class="{b.status}"><td>{ARM_LABELS[b.arm]}</td>{metrics}'
            f'<td><b>{STATUS_LABELS[b.status]}</b> · {reason}</td><td><a href="captures/trial-{i}.mcap">MCAP ↗</a></td></tr>'
        )
    mode = "合成示例" if req.mode == "fixture_only" else "已审批历史用例"
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>跨版本门禁 · {escape(req.candidate.name)}</title>
<style>
body{{background:#f4f7fa;color:#142d40;font:15px/1.6 system-ui;margin:0}}
main{{margin:auto;max-width:1160px;padding:4vw 3vw}}header{{background:#102b40;color:white;padding:26px;border-radius:12px}}
small{{letter-spacing:1px;color:#a2e1e1}}h1{{margin:8px 0;font-size:clamp(23px,3vw,34px)}}
section{{overflow:auto;border:1px solid #d9e3ea;border-radius:10px}}table{{border-collapse:collapse;background:white;width:100%;white-space:nowrap}}
th,td{{padding:10px 13px;text-align:left;border-bottom:1px solid #e3eaf0;font-variant-numeric:tabular-nums}}
th{{background:#e7eef5}}thead th{{background:#27465a;color:white}}td:nth-child(2),td:nth-child(4){{color:#526c80}}
b{{color:#ab351c}}.passed b,a{{color:#007267}}tr:not(.passed):has(td){{background:#fff2ec}}
td span{{font-size:13px;color:#526c80}}
nav{{display:flex;gap:20px;flex-wrap:wrap;margin:20px 0}}p{{color:#486276}}
</style><main><header><small>NAV2 TRIAGE / {mode} · 隔离仿真</small>
<h1>{escape(req.candidate.name)} · {STATUS_LABELS[gate.status]}　{passed} / 12</h1>
用例 {req.case_id[:12]}　历史修复 {req.reference_sha256[:12]} → 待测 {req.candidate.sha256[:12]}<br>
Nav2 {escape(gate.nav2)}　Gazebo {escape(gate.gazebo)}</header>
<nav><a href="candidate.diff">源码差异</a><a href="gate.json">判定记录</a><a href="review.json">监控事件</a><a href="junit.xml">JUnit XML</a></nav>
<section><table><thead><tr><th>断言</th><th>历史帧龄 ms</th><th>待测帧龄 ms</th>
<th>历史速度 m/s</th><th>待测速度 m/s</th><th>判定</th><th>证据</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></section>
<p>斜线分隔两次采样。原版复现保留故障对照。其余各项比较历史修复与待测发布节点。结论仅覆盖本用例。不授权合并或实车部署。</p></main></html>"""

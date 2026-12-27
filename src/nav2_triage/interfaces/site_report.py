"""Offline site review summary. No raw messages, operator prose, paths or scripts."""

from html import escape
from pathlib import Path

from nav2_triage.application.ports import InputError
from nav2_triage.application.workbench.acceptance import SCENARIOS, SiteReview

_NAMES = {
    "continuous_motion": "正常行驶",
    "expected_stop": "预期停车",
    "unexpected_stop": "异常停车",
    "insufficient": "证据缺失",
}

_ISSUES = {
    "missing_physical_session": "缺少实车场次记录",
    "missing_read_only_audit": "缺少只读权限核查记录",
    "review_not_closed": "本次调查尚未结案",
    "incomplete_run": "调查未完成",
    "device_mismatch": "设备不符",
    "target_mismatch": "设备配置不符",
    "software_mismatch": "软件版本不符",
    "no_capture": "未关联采集包",
    "offline_replay": "离线回放",
    "partial_capture": "录制不完整",
    "missing_reference": "缺少独立记录",
    "synthetic_reference": "合成标注",
    "reference_mismatch": "参考现象与场景不符",
    "motion_not_confirmed": "未能核实运动现象",
    "wrong_verdict": "结论类别不符",
    "wrong_reason": "原因不符",
    "wrong_boundary": "控制链边界不符",
    "missing_next_step": "无后续核查建议",
    "stale_case": "工单版本已变化",
    "not_latest_run": "请核对最新资料及调查",
    "duplicate_recording": "录制重复",
    "duplicate_reference": "参考记录重复",
    "unknown_case": "找不到工单",
    "corrupt_material": "托管资料校验失败",
}


def _labels(values: tuple[str, ...]) -> str:
    return " · ".join(escape(_ISSUES.get(x, x)) for x in values)


def render_site(result: SiteReview) -> str:
    ready = result.status == "ready_for_signoff"
    status = "待现场签核" if ready else "待补证"
    cards: list[str] = []
    for kind in SCENARIOS:
        rows = [r for r in result.results if r.trial.scenario == kind]
        total = len(rows)
        eligible = sum(not r.blockers for r in rows)
        count = f"{eligible} / {total}" if total else "未提交"
        cards.append(f"<div>{_NAMES[kind]}<b>{count}</b></div>")
    entries: list[str] = []
    for row in result.results:
        t = row.trial
        outcome = escape(row.reason or "未核验")
        reference = escape(row.reference_id or "—")
        findings = " · ".join(escape(f) for f in row.findings)
        entries.append(
            f"<article><h3>{_NAMES[t.scenario]} · NT-{t.case_id[:8].upper()} · v{t.version}</h3>"
            f"<p>预期 <code>{escape(t.expected_reason)}</code>　实际 <code>{outcome}</code></p>"
            f"<p>预期边界 {t.expected_boundary or '—'}　实际边界 {row.boundary or '—'}</p>"
            f"<strong>{_labels(row.blockers) or '具备复核条件'}</strong>"
            f"<p>参考编号 {reference}　采集提示 {findings or '—'}</p>"
            f"<details><summary>追溯标识</summary><pre>Case  {t.case_id}\nRun   {t.run_id}\n"
            f"ZIP   {row.archive_sha256 or '—'}\nMCAP  {row.recording_sha256 or '—'}\n"
            f"Input {row.input_sha256 or '—'}\nEvent {row.evidence_id or '—'}</pre></details></article>"
        )
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Nav2 Triage · 现场验收复核</title><style>
body{{margin:0;background:#f0f5f8;color:#163149;font:15px/1.6 system-ui;overflow-wrap:anywhere}}
main{{max-width:940px;margin:auto;padding:28px 4%}}header,article,section div{{padding:20px 24px;border-radius:10px}}
header{{background:#102b40;color:#fff}}header b{{color:#70e6d2}}h1,h3,p{{margin:6px 0}}
section{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:18px 0}}
article,section div{{background:white;border:1px solid #d9e5ed;margin-bottom:10px}}
section b{{display:block;font-size:21px;color:#006e68}}strong{{color:#96570a}}
pre{{white-space:pre-wrap}}summary{{cursor:pointer;color:#006e68}}footer{{color:#51687c;font-size:13px}}
</style><main><header><b>NAV2 TRIAGE　/　NT-013-G</b>
<h1>现场验收复核 · {status}</h1>
{escape(result.device_id)}　/　{escape(result.software_version)}　·　符合条件 {result.eligible} / {len(result.results)}
</header><section>{"".join(cards)}</section>
<strong>{_labels(result.blockers)}</strong>
<h2>逐案复核</h2>{"".join(entries)}
<footer>计划摘要　{result.plan_sha256}<p>仅检查已提交的资料。设备身份、现场权限与参考记录仍需人工核验。此页不构成实车验收证明。</p></footer></main></html>"""


def save_site(path: Path, result: SiteReview) -> None:
    if path.suffix.lower() != ".html":
        raise InputError("invalid_output", "Expected a new HTML file")
    content = render_site(result)
    try:
        with path.open("x", encoding="utf-8") as stream:
            stream.write(content)
    except FileExistsError as exc:
        raise InputError("output_exists", "Refusing to overwrite an existing report") from exc

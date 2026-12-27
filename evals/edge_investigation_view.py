"""Offline, filterable evidence review. All facts and guidance are rendered locally."""
# ruff: noqa: RUF001

from collections import Counter
from html import escape

from evals.edge_preflight_view import TITLES
from evals.retention_view import STYLE

FINDINGS = {
    "shared_stamps": (
        "多路记录与消息头均有长间隔",
        "多路记录存在共同空档，对应帧对的消息头间隔也都达到阈值。各传感器时钟尚未对齐，不能据此认定整机停顿。",
        "优先核查独立主机心跳与时钟跳变，逐路对照源端帧号、驱动重启记录与采集进程日志。",
    ),
    "scan_gap": (
        "扫描双时钟空档",
        "扫描记录和消息头间隔都达到阈值。参照流在此期间持续更新，优先检查扫描数据路径。",
        "对照雷达源端帧序号、驱动发布日志和接收端计数，定位缺失发生在哪一段。",
    ),
    "record_gap": (
        "仅扫描记录空档",
        "参照流持续更新，扫描记录间隔达到阈值，扫描头部时间增量较短。后续数据未能证实连续三对集中记录。",
        "补采发布、订阅回调及录包入队的单调时间，核对 DDS 丢包计数和写盘等待。",
    ),
    "record_burst": (
        "空档后集中记录",
        "参照流持续更新。扫描记录出现空档，随后连续三对扫描的记录间隔均不超过各自头部增量的一半。这只能说明记录节奏发生了变化。",
        "对照发布端、订阅回调与录包入队的单调时间，定位从哪里开始集中。核对帧号与队列深度，单凭录制无法排除丢帧。",
    ),
    "shared_gap": (
        "多路记录空档，头部证据不足",
        "记录时间轴上存在共同空档，至少一路消息头未能印证。先排查共用链路，局部重叠不能解释整段空档。",
        "比对独立主机心跳、调度延迟、录包队列、磁盘和 DDS 统计。核实各传感器是否共享时钟或驱动。",
    ),
    "source_clock": (
        "需核对时间戳",
        "消息头单独出现长间隔，或无法提供有效增量。无法在记录时间轴上确认同一段传感器中断。",
        "补采源端帧序号、硬件时间戳、驱动打戳方式与时钟同步记录。",
    ),
    "reference_coverage": (
        "参照证据不足",
        "至少一路参照不能支持连续性判断，不能据此排除共同中断。",
        "扩大前后录制区间，确认参照流频率、打戳方式、话题归属，并补充独立心跳。",
    ),
    "split_paths": (
        "参照流不一致",
        "里程计与 IMU 未能同时支持同一段共同空档。不能把分散的间隔累加成整机中断。",
        "核对 IMU 和里程计的独立性，检查各自发布队列、设备连接和回调线程。",
    ),
}
STATES = {
    "uncovered": "时间范围不足",
    "slow": "参照频率不足",
    "boundary": "空档跨越边界",
    "stamp_conflict": "时间戳异常",
    "continuous": "持续更新",
    "shared": "存在重叠",
}
TOOLS = {
    "scan_clocks": "对照扫描时钟",
    "odom_continuity": "核查里程计",
    "imu_continuity": "核查 IMU",
    "common_overlap": "求三路交集",
    "scan_followup": "核查随后三对扫描",
}
REASONS = {
    "compare_clocks": "区分头部与记录时间异常",
    "test_common_path": "查找共同空档",
    "cross_check_peer": "核对第二路参照",
    "check_joint_silence": "排除彼此错开的空档",
    "check_next_frames": "检查恢复后的记录节奏",
}
FOLLOW_STATES = {
    "compressed": "三对均集中记录",
    "not_compressed": "未连续满足三对",
    "short": "窗口内后续帧不足",
    "stamp_conflict": "头部异常或再次出现长间隔",
    "new_gap": "记录再次出现空档",
}


def ms(value):
    if value not in (None, "unknown") and 0 < abs(int(value)) < 1_000_000:
        return f"{int(value) / 1000:,.3f} μs"
    return "未知" if value in (None, "unknown") else f"{int(value) / 1e6:,.2f} ms"


def followup(start, values):
    result = [f'<div class="signal"><strong>后续扫描 · {FOLLOW_STATES[values["state"]]}</strong>']
    for i in range(1, int(values["pairs"]) + 1):
        end = values[f"row_{i}"]
        logged, stamped = ms(values[f"record_ns_{i}"]), ms(values[f"header_ns_{i}"])
        result.append(
            f'<div class="spread"><span>#{start} → #{end}</span><span>记录 {logged}</span><span>头部 {stamped}</span></div>'
        )
        start = end
    return "".join(result) + "</div>"


def comparison(summary):
    if summary is None:
        return ""
    fixed, clock = summary["all"], summary["clock"]
    return f"""<aside><strong>同一区间对照 · {fixed["pairs"]} 组</strong><br>
    按证据选择检查 {fixed["adaptive_calls"]} 次，按扫描时钟筛选 {clock["fixed_calls"]} 次，固定顺序查完可用项 {fixed["fixed_calls"]} 次。
    <br>与时钟规则、全部检查分别对比，结论分歧 {clock["decision_mismatches"]} / {fixed["decision_mismatches"]} 组，共用工具证据不一致 {clock["evidence_mismatches"]} / {fixed["evidence_mismatches"]} 组。
    <br><small>两种策略共用判据。只统计工具执行次数，结论一致率不代表故障诊断准确率。</small></aside>"""


def track(role, review, values):
    counts = review["density"][role]
    peak = max(1, max(counts))
    rects = "".join(
        f'<rect x="{i * 5}" width="4" height="30" opacity="{0.3 + 0.7 * n / peak:.2f}"><title>第 {i + 1} 格 · {n} 条</title></rect>'
        for i, n in enumerate(counts)
        if n
    )
    mark = ""
    if values["overlap_ns"] != "unknown":
        length = review["next_ns"] - review["start_ns"]
        x = 480 * (int(values["overlap_start_ns"]) - review["start_ns"]) / length
        w = 480 * int(values["overlap_ns"]) / length
        mark = f'<rect x="{x:.3f}" width="{w:.3f}" y="30" height="4" fill="#cd612a"/>'
    label = "里程计" if role == "odom" else "IMU"
    rows = (
        f"#{values['before_row']} → #{values['after_row']}"
        if values["before_row"] != "unknown"
        else "缺少边界帧"
    )
    return f"""<div class="signal"><div class="spread"><strong>{label} · {STATES[values["state"]]}</strong>
    <span>区间内 {values["inside"]} 条</span></div>
    <svg viewBox="0 0 480 34" preserveAspectRatio="none" role="img" aria-label="{label}到达分布">{rects}{mark}</svg>
    <small>最长重叠 {ms(values["overlap_ns"])}　{rows}　对应头部增量 {ms(values["pair_header_ns"])}</small></div>"""


def card(record, r):
    title, why, need = FINDINGS[r["finding"]]
    facts = {c["tool"]: {v["name"]: v["value"] for v in c["result"]["facts"]} for c in r["calls"]}
    scan = facts["scan_clocks"]
    lines = "".join(track(key, r, facts[key + "_continuity"]) for key in r["density"])
    if lines:
        lines += "<small>横轴为两帧扫描之间的记录时间。每格为区间的 1/96，绿色表示有记录，橙线标出最长连续空档。</small>"
    if "common_overlap" in facts:
        lines += f"<p>三路最长共同空档　{ms(facts['common_overlap']['overlap_ns'])}</p>"
    if "scan_followup" in facts:
        lines += followup(r["rows"][1], facts["scan_followup"])
    evidence = "".join(
        f'<div class="spread"><span>{i}　{TOOLS[c["tool"]]} · {REASONS[r["plans"][i - 1]["options"][0]["reason"]]}</span><code title="{c["result"]["evidence_ids"][0]}">{c["result"]["evidence_ids"][0][:16]}</code></div>'
        for i, c in enumerate(r["calls"], 1)
    )
    if r["comparison"]:
        for key, label in (("clock", "时钟规则"), ("all", "全部检查")):
            pair = r["comparison"][key]
            outcome = (
                "一致"
                if pair["same_decision"] and pair["same_common_results"]
                else "存在分歧，需核对"
            )
            evidence += f"<p>{label} · {pair['fixed_calls']} 次检查 · {outcome}</p>"
    ids = " · ".join(escape(t) for t in record["mapping"].values())
    start, end = r["rows"]
    label = "下一帧预计在留证窗外" if r["window_short"] else ""
    return f"""<div class="spread"><strong>{TITLES[record["id"]]}　#{start} → #{end}</strong><em>{label}</em></div>
    <h2>{title}</h2><p>{why}</p><div class="grid">
    <article>记录时间差<b>{ms(scan["record_ns"])}</b></article>
    <article>消息头时间差<b>{ms(scan["header_ns"])}</b></article></div>
    <p>相对时间　{r["start_ns"] / 1e9:,.3f} – {r["next_ns"] / 1e9:,.3f} s</p>{lines}
    <aside><strong>下一步取证</strong><br>{need}</aside>
    <details><summary>调查步骤与证据引用 · {len(r["calls"])} 项</summary>
    {evidence}<small>话题　{ids}<br>录制 SHA-256　{record["sha256"]}<br>调查 ID　{r["run_id"]}</small></details>"""


def render_review(report):
    records = report["recordings"]
    cases = [(record, r) for record in records for r in record["reviews"]]
    cases.sort(key=lambda item: item[1]["start_ns"] - item[1]["next_ns"])
    counts = Counter(r["finding"] for _, r in cases)
    pending = sum(rec["unreviewed"] for rec in records)
    choices = "".join(
        f'<option value="{k}">{title[0]} · {counts[k]}</option>'
        for k, title in FINDINGS.items()
        if counts[k]
    )
    sources = "".join(f'<option value="{r["id"]}">{TITLES[r["id"]]}</option>' for r in records)
    items = []
    for rec, r in cases:
        start, end = r["rows"]
        items.append(f"""<button data-case="{r["finding"]}" data-bag="{rec["id"]}" data-row="{start} {end}">
        <small>{TITLES[rec["id"]]} · #{start}</small><div class="spread">{FINDINGS[r["finding"]][0]}
        <strong>{(r["next_ns"] - r["start_ns"]) / 1e6:,.1f} ms</strong></div></button>
        <template>{card(rec, r)}</template>""")
    need = sum(r["accepted"]["kind"] == "collect" for _, r in cases)
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
    <title>多传感器调查 · Nav2 Triage</title><style>{STYLE}{CSS}</style>
    <main><header><div class="spread"><strong>NAV2 TRIAGE　/　EA-011</strong>
    <span><a href="index.html">采集预检与来源</a>　<a href="investigation.json">调查明细</a></span></div>
    <h1>多传感器时序调查</h1>
    本地规则规划 · 阈值 {report["window"]["silence_ms"]} ms · 已复核 {len(cases)} 段，未复核 {pending} 段</header>
    <div class="grid"><article>仅扫描记录空档<b>{counts["record_gap"] + counts["record_burst"]}</b><small>其中 {counts["record_burst"]} 段随后集中记录</small></article>
    <article>扫描双时钟空档<b>{counts["scan_gap"]}</b></article><article>多路共同空档<b>{counts["shared_gap"] + counts["shared_stamps"]}</b><small>其中 {counts["shared_stamps"]} 段各路头部间隔也长</small></article>
    <article>需补采或核对<b>{need}</b></article></div>
    {comparison(report["comparison"])}
    <section><div class="controls"><select aria-label="录制" id="source"><option value="">全部录制</option>{sources}</select>
    <select aria-label="排查方向" id="kind"><option value="">全部排查方向</option>{choices}</select>
    <input id="row" placeholder="起始扫描行号" aria-label="起始扫描行号" inputmode="numeric"><small id="count"></small></div>
    <div class="work"><div id="cases">{"".join(items)}</div><div id="detail" aria-live="polite"></div></div></section>
    <footer>仅对照记录与消息头时间。时间重叠不足以证明硬件失效、通信中断或停车原因。未使用云模型，结果不计入实车准入。</footer></main>
    <script>{JS}</script></html>"""


CSS = """
main{max-width:1310px;padding:26px 4%}section{padding:0;overflow:hidden}h2{margin:10px 0}
.spread,.controls{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}
.controls{justify-content:flex-start;padding:15px;border-bottom:1px solid #dde6ee}
select,input{max-width:100%;border:1px solid #c8d5df;background:#fff;color:inherit;padding:8px;border-radius:6px;font:inherit}
.work{display:grid;grid-template-columns:minmax(275px,34%) minmax(0,1fr)}
#cases{height:680px;overflow:auto;border-right:1px solid #dde6ee}
button{display:block;width:100%;font:inherit;padding:13px 16px;text-align:left;background:white;border:0;border-left:4px solid transparent;border-bottom:1px solid #edf1f5;color:inherit;cursor:pointer}
button[hidden]{display:none}button:hover{background:#f5faf9}button[aria-pressed=true]{background:#e6f5f1;border-left-color:#087968}
#detail{padding:22px;overflow-wrap:anywhere}em{font-style:normal;color:#954315;font-size:13px}
svg{display:block;background:#eff4f6;fill:#14857a;width:100%;height:36px;margin:5px 0}
.signal{margin:15px 0}aside{margin:17px 0;padding:14px 16px;background:#f0f6fa;border-radius:8px}
summary{color:#165e8d;cursor:pointer}details .spread{border-bottom:1px solid #edf1f5;padding:8px 0}
@media(max-width:780px){.work{display:block}#cases{height:206px;border-bottom:1px solid #dde6ee}#detail{padding:16px}.grid{grid-template-columns:1fr 1fr}b{font-size:18px}}
"""

JS = """
const byId=id=>document.getElementById(id);
const cases=Array.from(byId('cases').querySelectorAll('button'));
let selected;
function show(button){
 if(selected)selected.setAttribute('aria-pressed','false');
 selected=button;
 if(!button){byId('detail').textContent='没有符合条件的区间';return}
 button.setAttribute('aria-pressed','true');
 byId('detail').replaceChildren(button.nextElementSibling.content.cloneNode(true));
}
function filter(){
 const type=byId('kind').value, source=byId('source').value, row=byId('row').value.trim().replace(/^#/,'');
 let first=null,count=0;
 for(const btn of cases){
   const data=btn.dataset;
   btn.hidden=!!((type&&data.case!==type)||(source&&data.bag!==source)||(row&&data.row.split(' ')[0]!==row));
   if(!btn.hidden){count++;if(!first)first=btn}
 }
 byId('count').textContent=count+' 个区间 · 记录间隔降序';
 byId('cases').scrollTop=0;show(first);
}
for(const b of cases)b.addEventListener('click',()=>show(b));
document.addEventListener('input',filter);filter();
"""

"""Offline two-clock review. No bag payloads, network or external scripts."""
# ruff: noqa: RUF001

from html import escape

from evals.retention_view import STYLE

TITLES = {
    "indoor-basic": "室内 · 基础传感器",
    "indoor-full": "室内 · 多传感器",
    "outdoor": "室外",
    "local": "本地录制",
}
LABELS = {
    "record_only": "仅记录间隔",
    "both": "两者均长",
    "header_only": "仅消息头间隔",
    "unknown": "消息头不可比",
}
RISKS = {
    "clock_disagreement": "两套时钟对长间隔的判断有分歧，请核对驱动、缓存和记录路径。",
    "stamp_quality": "消息头存在无效值、重复或回退，请先确认时间来源。",
    "burst": "至少一半扫描记录间隔小于 1 ms，请勿据此自动设定雷达频率。",
    "window_short": "部分区间的下一帧可能落在事后窗口外。",
    "open_tail": "末帧之后仍有较长录制，未观察到下一帧，该段未计入闭合间隔。",
}


def track(name, t):
    def metric(key, field):
        return f"{t[key][field]:,.3f}" if t[key] else "—"

    return f"""<tr><th>{escape(name)}</th><td>{t["count"]:,}</td>
    <td>{metric("record", "median_ms")}</td><td>{metric("header", "median_ms")}</td>
    <td>{metric("record", "p99_ms")}</td><td>{metric("record", "max_ms")}</td>
    <td>{t["under_1ms"]:,}</td><td>{t["trailing_ms"]:,.1f}</td></tr>"""


def interval(e):
    header = f"{e['header_ms']:,.2f}" if e["header_ms"] is not None else "—"
    ref = f"{e['odom_max_silence_ms']:,.1f}" if e["odom_covers_interval"] else "覆盖不足"
    return f"""<tr data-type="{e["class"]}" data-gap="{e["record_ms"]}">
    <th>{e["start_ms"] / 1000:,.3f} s<br><small>#{e["rows"][0]} → #{e["rows"][1]}</small></th>
    <td>{LABELS[e["class"]]}</td><td>{e["record_ms"]:,.2f}</td><td>{header}</td>
    <td>{e["odom_between"]}</td><td>{ref}</td><td class="result"></td></tr>"""


def panel(r):
    src = r["source"]
    tracks = "".join(track(src["mapping"][k], r["tracks"][k]) for k in ("scan", "odom"))
    notes = "".join(f"<li>{RISKS[x]}</li>" for x in r["risks"])
    facts = " · ".join(f"{LABELS[k]} {n}" for k, n in r["classes"].items() if n)
    rows = "".join(interval(e) for e in sorted(r["intervals"], key=lambda x: -x["record_ms"]))
    cmds = sum(
        t["count"]
        for t in src["topics"].values()
        if t["type"] in ("geometry_msgs/msg/Twist", "geometry_msgs/msg/TwistStamped")
    )
    return f"""<section id="{r["id"]}"><small>{src["span_ns"] / 1e9:,.1f} 秒　/　{src["messages"]:,} 条消息　/　Twist 类 {cmds} 条　/　SHA256 {src["sha256"][:12]}</small>
    <h2>{TITLES[r["id"]]}</h2><div class="scroll"><table><thead><tr><th>信号</th><th>帧数</th>
    <th>记录中位</th><th>头部中位</th><th>记录 P99</th><th>记录最大</th><th>小于 1 ms</th><th>尾部空档</th>
    </tr></thead><tbody>{tracks}</tbody></table></div><ul>{notes}</ul>
    <strong>{facts or "未见达到阈值的闭合间隔"}</strong>
    <details><summary>按记录间隔从长到短复查 · <span></span></summary>
    <div class="scroll data"><table><thead><tr><th>前帧相对时间 / 行号</th><th>类型</th><th>记录间隔</th>
    <th>头部间隔</th><th>里程计条数</th><th>里程计最大空档</th><th>下一帧</th></tr></thead><tbody>{rows}</tbody></table></div></details>
    </section>"""


def render(report, *, investigate=False):
    manifest = report["manifest"]
    source = "本地单文件 · 无独立事件标签"
    if manifest:
        source = f"""数据由 {escape(manifest["creator"])} 提供 · <a href="https://doi.org/10.5281/zenodo.19894190">{escape(manifest["title"])}</a>
        · <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a> · 本页由原始录制计算时序摘要。"""
    window = report["window"]
    threshold = window["silence_ms"]
    rows = report["recordings"]
    count = sum(r["tracks"]["scan"]["record_gaps"] for r in rows)
    only = sum(r["classes"]["record_only"] for r in rows)
    panels = "".join(panel(r) for r in rows)
    nav = "　".join(f'<a href="#{r["id"]}">{TITLES[r["id"]]}</a>' for r in rows)
    if investigate:
        nav = '<a href="investigation.html">打开多传感器调查 →</a>　·　' + nav
    options = "".join(f'<option value="{k}">{s}</option>' for k, s in LABELS.items())
    page = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>采集预检 · Nav2 Triage</title><style>{STYLE}
    main{{max-width:1210px}}h2{{margin:5px 0 14px}}.scroll{{overflow:auto}}.data{{max-height:420px}}
    th,td{{padding:10px;text-align:right;border-bottom:1px solid #e1e8ee}}th:first-child{{text-align:left}}
    table{{font-size:14px;width:100%;min-width:810px;font-variant-numeric:tabular-nums;border-collapse:collapse}}
    thead th{{position:sticky;top:0;background:#eaf0f6}}summary{{color:#195a82;cursor:pointer;padding:10px 0}}
    .bar9{{display:flex;flex-wrap:wrap;align-items:center;gap:14px}}input,select{{font:inherit;padding:6px;border:1px solid #a6becb;border-radius:5px}}input{{width:110px}}
    .warn{{color:#a3451b;background:#fff4ed}}article b{{color:#154968}}section:first-of-type{{border-left:5px solid #108675}}
    </style><main><header><strong>NAV2 TRIAGE　/　EA-009</strong><h1>采集预检 · 双时钟对照</h1>
    {nav}　·　<a href="preflight.json">原始指标</a></header>
    <div class="grid"><article>扫描帧<b>{sum(r["tracks"]["scan"]["count"] for r in rows):,}</b></article>
    <article>记录间隔 ≥ {threshold} ms<b>{count}</b></article>
    <article>仅记录侧达到阈值<b>{only}</b></article>
    <article>下一帧预计在窗外<b id="total">{sum(r["outside_window"] for r in rows)}</b></article></div>
    <section><h3>一次录制能等到下一帧吗？</h3>
    <div class="bar9"><label>事后窗口 <input type="number" id="post" min="1" max="3600000" value="{window["post_ms"]}"> ms</label>
    <label>明细筛选 <select id="group"><option value="">全部间隔</option>{options}</select></label>
    <label><input id="outside" style="width:auto" type="checkbox">仅看窗外</label></div>
    <p>假定每个间隔都能独立触发，前帧后 {threshold} ms 触发，窗口右端不含。仅推算时间覆盖，实际采集只取首个触发，缓存、调度和磁盘会影响结果。修改仅用于本页预览，筛选不改变总数。</p>
    <small>分别计算相邻扫描的记录时间差和消息头时间差。表中间隔单位为 ms。里程计空档包含区间边界。长间隔只能作为排查线索，缺少导航任务、保护状态和独立故障标注时无法确定停车原因。</small></section>
    {panels}<footer>{source}</footer></main>"""
    return page + JS.replace("__LIMIT__", str(threshold))


JS = """<script>
function update(){
 const input=document.getElementById('post');
 if(!input.value||!input.checkValidity())return;
 const limit=__LIMIT__+input.valueAsNumber, group=document.getElementById('group').value;
 const outside=document.getElementById('outside').checked;
 let total=0;
 for(const panel of document.querySelectorAll('details')){
   let visible=0;
   for(const row of panel.querySelectorAll('tr[data-gap]')){
     const miss=Number(row.dataset.gap)>=limit, cell=row.querySelector('.result');
     const triggered=row.dataset.type!=='header_only';
     cell.textContent=miss?'窗外':triggered?'窗内':'未触发';
     cell.classList.toggle('warn',miss);
     if(miss)total++;
     row.hidden=(outside&&!miss)||(group!==''&&row.dataset.type!==group);
     if(!row.hidden)visible++;
   }
   panel.querySelector('span').textContent=visible+' 个区间';
 }
 document.getElementById('total').textContent=total;
}
document.addEventListener('input',update);update();
</script></html>"""

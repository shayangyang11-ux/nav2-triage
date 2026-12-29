# ruff: noqa: RUF001
"""Offline decision sheet. Every score links to a case or a reproducible trace."""

from html import escape

from evals.nav2_view import CSS, cite
from evals.retention_view import STYLE

LABELS = {
    "plain": "词项重合",
    "enhanced": "增强规则",
    "hybrid": "模型选文件＋增强规则定位",
    "agent": "模型两步定位",
    "fixed": "固定次序",
    "greedy": "贪心取证",
    "lookahead": "两步前瞻",
}

LAYOUT = """
main{max-width:1240px}header{padding:6px 18px}h1{line-height:1.3}td{font-variant-numeric:tabular-nums}
details{border-top:1px solid #dce5ee;padding:12px 0}summary{font-weight:600;cursor:pointer}
summary:hover,a:hover{color:#067968}.sub{font-size:14px;color:#496478}
.grid article{border-top:3px solid #146578;padding:14px}article b{color:#0c4f60}
td strong{white-space:nowrap}section>p{max-width:85ch}
.scroll{max-width:100%;overflow-x:auto}.scroll:focus-visible{outline:2px solid #146578}
@media(max-width:940px){th,td{white-space:nowrap}td:first-child,th:first-child{position:sticky;left:0;
background:#f4f8fa;white-space:normal;min-width:76px;max-width:105px;padding:8px}}
@media(max-width:620px){main{padding:14px}h1{font-size:24px}section{padding:12px}}
"""


def _cost(r):
    return "未知" if r["cost_microcny"] is None else f"¥{r['cost_microcny'] / 1e6:.6f}"


def _source(source):
    if source is None:
        return (
            "<section><h2>上游代码定位</h2>本次未提供 Nav2 源码缓存，没有运行定位对照。</section>"
        )
    count = len(source["cases"])
    ref = source["full_index_reference"]
    rows = []
    for key, r in source["summary"].items():
        rows.append(f"""<tr><td>{LABELS[key]}</td><td>{r["retrieved"]}</td><td>{r["visible"]}</td>
        <td>{r["correct_file"]}</td><td>{r["wrong_file"]}</td><td>{r["abstained"]}</td>
        <td><strong>{r["nearby"]}</strong></td><td>{r["exact"]}</td><td>{r["steps"]}</td>
        <td>{r["tokens"] if r["tokens"] is not None else "未知"}</td><td>{_cost(r)}</td></tr>""")
    details = []
    for i, c in enumerate(source["cases"], 1):
        anchor = cite(c, c["target"], c["anchors"][0])
        records = []
        for name, r in c["methods"].items():
            result = (
                "精确"
                if r["exact"]
                else "邻近"
                if r["nearby"]
                else "未提交"
                if not r["cited"]
                else "行号偏离"
                if r["correct_file"]
                else "选错文件"
                if not r["retrieved"]
                else "定位到其他文件"
            )
            if result == "行号偏离" and r.get("line_distance") is not None:
                result = f"偏离 {r['line_distance']} 行"
            choice = cite(c, r["file"], r["line"])
            files = "、".join(escape(p.split("/")[-1]) for p in r["files"])
            records.append(
                f"<tr><td>{LABELS[name]}</td><td>{files or '—'}</td><td>{r['shown_lines']}</td>"
                f"<td>{choice}</td><td>{result}</td></tr>"
            )
        proposal = ""
        if item := c["proposal"]:
            proposal = (
                f"<aside><strong>模型假设，尚待复核</strong><p>{escape(item['mechanism'])}</p>"
                f"<p>模型建议的检查　{escape(item['probe'])}</p></aside>"
            )
        ref_row = c["full_index"]
        details.append(f"""<details><summary>{i:02}　{escape(c["title"])}</summary>
        <p>{escape(c["symptom"])}</p><p>修复前参照位置　{anchor}　行号 {"、".join(map(str, c["anchors"]))}</p>
        <div class="scroll" tabindex="0"><table><thead><tr><th>方法</th><th>入选文件</th><th>展示行数</th><th>提交位置</th><th>复核</th></tr></thead>
        <tbody>{"".join(records)}</tbody></table></div>
        <p>全文检索参考　{cite(c, ref_row["file"], ref_row["line"])}</p>{proposal}</details>""")
    note = "未提供历史模型回执，模型成绩留空。"
    if source["model"]:
        pair = next(p for p in source["comparisons"] if p["reference"] == "hybrid")
        metric = pair["metrics"]["nearby"]
        note = (
            f"{escape(source['model'])} 回放。在模型选出的相同片段上，模型定位相对增强规则新增 {len(metric['gains'])} 例邻近命中，"
            f"丢失 {len(metric['losses'])} 例。历史请求共 {source['historical_requests']} 次。"
            "混合方案复用第一步，费用包含在两步模型方案中。"
        )
    return f"""<section><h2>上游代码定位　/　{count} 个历史修复</h2>
    <p>先看同一份目录与符号，再选两个文件，在最多 25,500 字节的片段预算内提交一行。
    邻近指同一文件内距改动不超过 3 行，包含精确命中。未提交保留在分母中。</p>
    <div class="scroll" tabindex="0"><table><thead><tr><th>方法</th><th>文件入选</th><th>锚点可见</th><th>文件正确</th><th>文件错误</th><th>未答</th>
    <th>邻近</th><th>精确</th><th>步骤</th><th>Token</th><th>历史估费</th></tr></thead>
    <tbody>{"".join(rows)}</tbody></table></div><aside><p>{note}</p></aside>
    <p class="sub">另列全文检索参考。允许规则读取全库时，文件正确 {ref["correct_file"]} 例，邻近 {ref["nearby"]} 例，
    精确 {ref["exact"]} 例。历史修复只衡量定位一致性，链接指向 GitHub 的修复前代码。</p>
    {"".join(details)}</section>"""


def _probes(report):
    rows = []
    for name, m in report["mask_summary"].items():
        s = report["summary"][name]
        rows.append(f"""<tr><td>{LABELS[name]}</td><td>{s["verified"]}/{s["cases"]}</td>
        <td><strong>{m["verified"]}/{m["cases"]}</strong></td><td>{m["probes"]}</td>
        <td>{m["ambiguous"]}</td><td>{m["refuted"]}</td><td>{m["fully_cited"]}/{m["cases"]}</td></tr>""")
    differences = []
    for row in report["masks"]:

        def describe(r, visible):
            choices = " → ".join("p" + str(visible[int(h["probe"][1:])]) for h in r["history"])
            return f"{choices}　{'通过' if r['verified_unique'] else '待复核'}"

        greedy, forward = (row["methods"][name] for name in ("greedy", "lookahead"))
        if greedy["verified_unique"] != forward["verified_unique"]:
            differences.append(
                f"<tr><td>{escape(row['label'])}</td><td>p{row['hidden'][0]}、p{row['hidden'][1]}</td>"
                f"<td>{describe(greedy, row['visible'])}</td><td>{describe(forward, row['visible'])}</td></tr>"
            )
    return f"""<section><h2>时间戳行为辨识　/　每次最多检查两份记录</h2>
    <p>三版仿真各有六份可查记录。每次隐藏两份，从其余四份里最多选两份。所有未查记录和对照记录用于事后复核。只有唯一解释且未被留出记录推翻才通过。
    下表除原始列外均按遮挡回放统计，三种策略均在本地执行。</p>
    <div class="scroll" tabindex="0"><table><thead><tr><th>策略</th><th>原始</th><th>遮挡后</th><th>检查次数</th><th>多解</th><th>被推翻</th><th>引用完整</th></tr></thead>
    <tbody>{"".join(rows)}</tbody></table></div>
    <details open><summary>贪心和前瞻结论不同的回放　{len(differences)} 次</summary>
    <div class="scroll" tabindex="0"><table><thead><tr><th>登记版本</th><th>隐藏记录</th><th>贪心取证</th><th>两步前瞻</th></tr></thead>
    <tbody>{"".join(differences)}</tbody></table></div></details></section>"""


def render(report):
    source, probes, field = report["source"], report["probes"], report["field"]
    n = len(source["cases"]) if source else "—"
    count = field["events"] if field else "—"
    coverage = "本次没有提供外部录制。"
    if field:
        coverage = (
            f"已核对 {len(field['recordings'])} 份 DB3，发现 {count} 次指令变化。"
            "缺少完整控制链和独立根因标签，全部排除在根因评分之外。"
        )
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Nav2 Triage · 调查策略对照</title><style>{STYLE}{CSS}{LAYOUT}</style><main>
    <header><small>NAV2 TRIAGE　/　P2-C　/　离线复核</small>
    <h1>相同取证预算下，哪一步有收益？</h1>
    <p>按任务分别核对定位、调查成本和证据。未新增模型请求。</p></header>
    <div class="grid"><article><small>上游历史修复</small><b>{n}</b>核对文件与行号</article>
    <article><small>遮挡回放</small><b>{len(probes["masks"])}</b>由 {len(probes["cases"])} 个版本派生</article>
    <article><small>实录指令变化</small><b>{count}</b>仅复核覆盖范围</article></div>
    {_source(source)}{_probes(probes)}
    <section><h2>实录证据边界</h2>{coverage}</section>
    <footer>历史样本有限，策略设计者已知修复内容。当前结果无法推断生产定位准确率或人工排查耗时。
    完整引用与逐例回执见同目录 <a href="value.json">value.json</a>。</footer></main></html>""".encode()

"""Static evidence index. No external resources, script, or model-generated HTML."""

from html import escape

STYLE = """
* {box-sizing:border-box}
body{margin:0;background:#f3f6fa;color:#18334a;font:15px/1.6 system-ui,'Microsoft YaHei',sans-serif}
main{max-width:1160px;margin:auto;padding:32px 24px}
header{background:#102942;color:white;border-radius:12px;padding:26px 30px}
header small{letter-spacing:2px;color:#8de0cf;font-weight:700}
h1{font-size:28px;margin:10px 0 2px}h2{font-size:19px;margin:28px 0 8px}
header a{color:white;float:right}a{color:#115e90;text-underline-offset:4px}
p{margin:6px 0;color:#52697d}header p{color:#dce9f3}
.tiles{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-top:16px}
.tiles.followups{grid-template-columns:repeat(auto-fit,minmax(min(220px,100%),1fr))}
article,section{background:white;border:1px solid #d7e1eb;border-radius:9px}
article{padding:17px 20px}strong{display:block;font-size:26px;color:#103550}
section{overflow:auto;margin:12px 0}table{width:100%;text-align:left;border-collapse:collapse;font-size:14px}
th,td{padding:12px 16px;white-space:nowrap;border-bottom:1px solid #edf1f5}
th{background:#e8eff6;color:#385670;font-weight:600}tr:hover{background:#f5fafc}
code{color:#476178;font-size:13px}b{color:#096855}.bad{color:#af342a}
@media(max-width:700px){main{padding:12px}header{padding:19px}h1{font-size:22px}
.tiles{grid-template-columns:1fr 1fr;gap:8px}article{padding:12px}strong{font-size:22px}
header a{float:none;display:block}th,td{padding:10px}}
"""
EDGES = {
    "upstream_to_smoothed": "上游 → 平滑",
    "smoothed_to_output": "平滑 → 输出",
    "output_to_odometry": "输出 → 反馈",
}
VERDICTS = {
    "inconclusive": "补采",
    "expected_stop": "符合预期",
    "mechanism_supported": "有机制证据",
    "boundary_localized": "边界定位",
}


def _link(name: str, row: dict) -> str:
    key = row["case"]
    if row["status"] == "error":
        return '<b class="bad">' + escape(row["terminal"]) + "</b>"
    file = escape(f"{name}/{key}")
    status = "<b>通过</b>" if row["correct"] else '<b class="bad">未通过</b>'
    link = f'<a href="{file}.json">JSON</a>'
    if name != "rules":
        link += f'　<a href="{file}.html">调查报告</a>'
    return status + "　" + link


def _observed(row: dict) -> str:
    value = VERDICTS.get(row["verdict"], row["verdict"] or row.get("terminal", "—"))
    edge = EDGES.get(row["boundary"])
    return escape(f"{value} · {edge}" if edge else value)


def _runtime(data: dict | None) -> str:
    if not data:
        return ""
    rows = []
    for key, title in (("fixed", "原脚本顺序"), ("guided", "动态建议顺序")):
        s = data[key]
        rows.append(f"""<tr><td>{title}</td><td>{s["correct"]} / {s["total"]}</td>
        <td>{s["collected"]}</td><td>{s["failures"]} / {s["refusals"]} / {s["cancelled"]}</td>
        <td>{s["executions"]}</td><td>{s["timing"]["p50_us"]} / {s["timing"]["p95_us"]}</td></tr>""")
    return f"""<h2>运行成本与策略对照 · NT-011-E</h2>
    <p>同一批 {data["cases"]} 个合成场景各运行 {data["repeats"]} 轮。两种离线策略使用相同的工具、权限和预算。耗时仅含调查运行。<a href="runtime/comparison.json">逐步记录与原始计时 ↗</a></p>
    <section><table><thead><tr><th>策略</th><th>判断与补采符合预期</th><th>主动补采</th>
    <th>失败 / 拒答 / 取消</th><th>工具执行</th><th>P50 / P95 · µs</th></tr></thead>
    <tbody>{"".join(rows)}</tbody></table></section>
    <p>导航与观测检查 · 串行 P50 {data["serial"]["p50_us"]} µs　双线程 P50 {data["parallel"]["p50_us"]} µs　结果一致 {data["equivalent"]} / {data["guided"]["total"]} 轮。</p>
    <p>直接调用两个检查 · 重算速度链 P50 {data["fresh"]["p50_us"]} µs　复用速度链 P50 {data["shared"]["p50_us"]} µs。上方串行和双线程计时另含调度与权限校验。</p>
    <p>按串行一路计数的离线穷举共执行 {data["exhaustive_executions"]} 次工具。重复测量不增加独立样本量。<a href="transforms/covered.html#agent">查看分步成本 ↗</a></p>"""


def _planning(items: list[dict]) -> str:
    if not items:
        return ""
    return f"""<h2>调查决策与现场补采 · NT-011-D</h2>
    <p>既有报告的决策和补采检查通过 {sum(r["correct"] for r in items)} / {len(items)} 项。在“调查决策回放”切换步骤。前两个案例可在第 6 步对照建议检查与实际选择。</p>
    <div class="tiles followups">
    <article>扫描时间戳异常<br><a href="followups/stale.html#planning">回放扫描追查 ↗</a></article>
    <article>TF 日志与录制不一致<br><a href="transforms/covered.html#planning">复核变换证据 ↗</a></article>
    <article>多个观测源参与超时检查<br><a href="configuration/multiple.html#capture">查看补采单 ↗</a></article></div>"""


def _transforms(items: list[dict]) -> str:
    if not items:
        return ""
    labels = {
        "covered": "双时刻插值",
        "future": "向未来外推",
        "past": "向过去外推",
        "broken": "坐标系断链",
        "gap": "采样间隙超限",
        "latest": "最新公共时刻",
        "unknown": "缺少查询时间",
    }
    links = []
    for item in items:
        name = item["name"]
        label = labels[name]
        badge = "<b>通过</b>" if item["correct"] else '<b class="bad">未通过</b>'
        links.append(f'<article>{badge}　<a href="transforms/{name}.html">{label} ↗</a></article>')
    return f"""<h2>时序变换链 · NT-011-C</h2>
    <p>对照相同的停车事件。青色线段为动态变换的采样范围。查询标记落在范围外时不输出位姿。七项衍生检查单独计分。</p>
    <div class="tiles followups">{"".join(links)}</div>"""


def _configurations(items: list[dict]) -> str:
    if not items:
        return ""
    labels = {
        "protection": "区域启用",
        "conflict": "区域禁用",
        "missing": "缺少快照",
        "single": "单观测源",
        "multiple": "多观测源",
    }
    statuses = {
        "consistent": "配置一致",
        "limited": "无法唯一归因",
        "missing": "缺少配置",
        "conflict": "配置冲突",
    }
    links = []
    for item in items:
        name = item["name"]
        label = labels[name]
        badge = "<b>通过</b>" if item["correct"] else '<b class="bad">未通过</b>'
        status = statuses.get(item["status"], "未发布")
        links.append(
            f'<article>{escape(item["case"])}　{badge}<br><a href="configuration/{name}.html">{label} ↗</a><p>{status}</p></article>'
        )
    return f"""<h2>同一录制下的部署配置对照 · NT-011-B</h2>
    <p>先比较 N03 的三份参数条件。再看 A03 中启用第二个观测源后归因如何变化。通过表示符合预期判据。</p>
    <div class="tiles followups">{"".join(links)}</div>"""


def _followups(items: list[dict]) -> str:
    if not items:
        return ""
    labels = {
        "tf": "坐标变换错误日志",
        "first-frame": "扫描首帧与停车请求",
        "stale": "扫描时间戳变化",
    }
    links = []
    for item in items:
        name = item["name"]
        label = labels[name]
        badge = "<b>通过</b>" if item["correct"] else '<b class="bad">未通过</b>'
        links.append(
            f'<article>{escape(item["case"])}　{badge}<br><a href="followups/{name}.html">{label} ↗</a></article>'
        )
    return f"""<h2>无效观测源追查 · NT-011</h2>
    <p>打开“候选原因与证据”回查原始记录。三个案例复用下方合成素材。追查结果单独核对。基础评测仍为 12 项。</p>
    <div class="tiles followups">{"".join(links)}</div>"""


def render(result: dict) -> str:
    groups = result["groups"]
    s = groups["scripted"]["summary"]
    status = "本地回归通过" if result["passed"] else "本地回归未通过"
    cards = [
        ("异常边界命中", f"{s['boundary_hits']} / 6"),
        ("正常停车判对", f"{s['expected']} / 3"),
        ("正确弃答与补采", f"{s['abstain']} / 3"),
        ("执行失败", str(s["failures"])),
    ]
    tiles = "".join(f"<article>{title}<strong>{value}</strong></article>" for title, value in cards)
    rows = []
    for a, b in zip(groups["rules"]["rows"], groups["scripted"]["rows"], strict=True):
        key = b["case"]
        title = escape(result["targets"][key]["title"])
        desc = _observed(b)
        if _observed(a) != desc:
            desc = "规则 " + _observed(a) + "<br>脚本 " + desc
        rows.append(f"""<tr><td><code>{key}</code>　{title}</td><td>{desc}</td>
        <td>{_link("rules", a)}</td><td>{_link("scripted", b)}</td>
        <td>{b.get("first_evidence_ms", "—")} / {b.get("elapsed_ms", "—")}</td></tr>""")
    archive = []
    for name, g in groups.items():
        if not name.startswith("archive-"):
            continue
        for row in g["rows"]:
            cost = "—" if row["microcny"] is None else f"¥{row['microcny'] / 1e6:.6f}"
            archive.append(f"""<tr><td>{escape(row["model"])}</td><td>{row["case"]} · {escape(row["rules"])}</td>
            <td>{escape(row["terminal"])}{" · 规则兜底" if row["fallback"] else ""}</td>
            <td>{row["harness_ms"]} ms</td><td>{cost}</td><td>{_link(name, row)}</td></tr>""")
    extra = (
        ""
        if not archive
        else f"""
    <h2>历史云端样本 · 单独核对</h2><p>仅导入既有运行。失败计入样本。兜底不算模型命中。估价按归档费率计算。</p>
    <section><table><thead><tr><th>模型</th><th>案例与规则</th><th>终态</th><th>调查耗时</th><th>估价</th><th>记录</th></tr></thead>
    <tbody>{"".join(archive)}</tbody></table></section>"""
    )
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>导航停车回归 · Nav2 Triage</title><style>{STYLE}</style><main>
    <header><a href="results.json">原始评测数据 ↗</a><small>NAV2 TRIAGE　/　NT-008</small>
    <h1>导航停车回归 · {status}</h1><p>内部预览　{escape(result["package"])}　/　{escape(result["variant"])}
    固定规则 {groups["rules"]["summary"]["correct"]}/12　脚本 Agent {s["correct"]}/12</p></header>
    <div class="tiles">{tiles}</div>{_runtime(result.get("runtime"))}{_planning(result.get("planning", []))}
    {_transforms(result.get("transforms", []))}
    {_configurations(result.get("configuration", []))}
    {_followups(result.get("followups", []))}<h2>逐案复核</h2>
    <p>上方指标取自脚本 Agent。两条路径共用领域规则。首证从调查开始计时。全程包含预检。单位均为毫秒。</p>
    <section><table><thead><tr><th>合成工况</th><th>观测结论</th><th>固定规则</th><th>脚本 Agent</th><th>首证 / 全程</th></tr></thead>
    <tbody>{"".join(rows)}</tbody></table></section>{extra}
    <p>基础评测的 A05 未启用日志追查。该项只验证边界定位与归因限制。数据均为开发可见的合成录制。实车和模型泛化表现尚未验证。</p>
    </main></html>"""

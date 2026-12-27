"""Offline evidence, withheld-source decisions and counterexamples."""
# ruff: noqa: RUF001

from html import escape

from evals.retention_view import STYLE

LABEL = {
    "command": "速度指令",
    "motion": "刚体位移",
    "monitor": "保护状态",
    "scan": "扫描与参数",
    "ingress": "适配器入口",
    "stamp_changed": "入口新鲜，发布戳被改旧",
    "already_old": "入口帧已过期，发布戳保留",
    "guard_stop": "障碍物保护",
    "arrival_gap": "扫描到达中断",
    "forward": "正常放行",
    "collect_evidence": "需补采",
    "review_conflict": "暂停归因，复核冲突",
    "rule": "条件规则",
    "cross_rule": "增加交叉检查的规则",
    "planner": "受限规划器",
    "serial": "每次补一项",
    "all": "一次补全所有缺项",
    "pass": "放行",
    "blocked": "输出归零",
    "moving": "有位移",
    "still": "无位移",
    "invalid": "观测源无效",
    "clear": "未触发",
    "guard": "触发 Guard",
    "expired": "仍在到达，帧已旧",
    "gap": "到达间隔超限",
    "near": "保护区内",
    "fresh": "新鲜且在区外",
    "fresh_changed": "新鲜输入被改旧",
    "old_preserved": "原样传入旧帧",
    "mixed": "两次观测不一致",
    "other": "未覆盖的状态",
}
NEED = {
    "command": "对齐保护节点前后的非零请求与输出，保留发布者和时刻",
    "motion": "核对同窗位移反馈、时间基准和单位",
    "monitor": "补录保护状态迁移和触发源",
    "scan": "核对同窗扫描、超时参数和保护区设置",
    "ingress": "按同一帧号配对适配器入口采集戳与发布头，保留两端时钟依据",
}


def fields(row):
    return {r["tool"]: {f["name"]: f["value"] for f in r["result"]["facts"]} for r in row["calls"]}


def chain(run):
    return " → ".join(LABEL[r["tool"]] for r in run["calls"])


def reading(row):
    full = row["full"]
    facts = fields(full)
    parts = []
    for call in full["calls"]:
        key = call["tool"]
        values = facts[key]
        text = " · ".join(f"{escape(k)}={escape(v)}" for k, v in values.items() if k != "state")
        parts.append(
            f"<p><strong>{LABEL[key]}　{LABEL[values['state']]}</strong><br><small>{text}<br>证据 {call['result']['evidence_ids'][0]}</small></p>"
        )
    blind = row["without_input"]
    request = "；".join(NEED[k] for k in blind["evidence"]["required"])
    conflict = row["partial_conflicts"]["command"]
    groups = "、".join(" ＋ ".join(LABEL[k] for k in group) for group in conflict["conflicts"])
    return f"""<details><summary>#{row["trial"]}　{escape(row["case"])}　{LABEL[full["decision"]]}</summary>
    <p>{chain(full)}</p>
    <p>遮掉入口　{LABEL[blind["decision"]]}　{request}</p>
    <p>派生测试 · 反转运动反馈并遮掉指令　{LABEL[conflict["planner"]]}<br>
    已查证据中的最小不相容组合　{groups or "无"}。先核对数据归属、时钟和试验条件。</p>
    <small>以下为未扰动的两次探测。时间单位为 ns，距离为 mm，位移为 μm。</small>
    {"".join(parts)}<small>MCAP SHA-256　{row["sources"]["recording_sha256"]}</small></details>"""


def pair_table(rows, pair):
    items = []
    for i in pair:
        row = rows[i]
        facts = fields(row["full"])
        scan = facts["scan"]

        def ages(obj, key):
            return " / ".join(f"{int(obj[key + '_' + str(j)]) / 1e6:g}" for j in (1, 2))

        items.append(f"""<tr><th>#{i}</th><td>{ages(scan, "age_ns")}</td><td>{int(scan["timeout_ns_1"]) / 1e6:g}</td>
        <td>{ages(facts["ingress"], "input_age_ns")}</td><td>{LABEL[row["full"]["decision"]]}</td></tr>""")
    return f"""<h3>{escape(rows[pair[0]]["case"])}</h3><div class="scroll"><table><thead><tr>
    <th>组</th><th>发布帧龄</th><th>超时阈值</th><th>入口帧龄</th><th>加入入口后</th></tr></thead>
    <tbody>{"".join(items)}</tbody></table></div>"""


def inventory(public):
    if not public:
        return ""
    rows = "".join(
        f'<div class="line"><strong>{escape(r["recording"])}</strong><span>扫描 {r["scan"]}　里程计 {r["odom"]}　/cmd_vel {r["cmd_vel"]}　监测状态 {r["monitor"]}</span></div>'
        for r in public["recordings"]
    )
    return f"""<section><h2>公开实录 · 仅检查覆盖</h2>{rows}
    <p>缺少同一事件的成对指令、监测器绑定、运行参数与同步探测。未与仿真拼接，未签发停车归因。</p>
    <small>{escape(public["creator"])} · ROSBOT PLUS · <a href="https://doi.org/10.5281/zenodo.19894190">原录制</a> · <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a> · 派生通道统计</small></section>"""


def render(report):
    cases = report["cases"]
    n = len(cases)
    pairs = report["indistinguishable_pairs"]
    scores = report["scores"]
    checks = report["checks"]
    batches = "".join(
        f"<tr><th>{LABEL[k]}</th><td>{v['rounds']}</td><td>{v['items']}</td><td>{v['unnecessary']}</td><td>{v['errors']}</td></tr>"
        for k, v in scores.items()
    )
    conflicts = "".join(
        f"<tr><th>{LABEL[k]}</th><td>{v['complete_matches']} / {n}</td><td>{v['partial_conflicts_found']} / {4 * n}</td><td>{v['hidden_motion_held']} / {n}</td><td>{v['partial_unsupported_claims']}</td></tr>"
        for k, v in checks.items()
    )
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
    <title>跨来源停车调查 · Nav2 Triage</title><style>{STYLE}{CSS}</style>
    <main><header><div class="line"><strong>NAV2 TRIAGE　/　EA-012</strong><a href="comparison.json">原始调查与对照明细</a></div>
    <h1>停车原因能从下游记录看出来吗？</h1>
    Nav2 Collision Monitor × Gazebo 单刚体 · 离线复核 · 本地确定性规划</header>
    <div class="grid"><article>已核验实验<b>{n} 组</b></article><article>下游观测相同、成因不同<b>{len(pairs)} 对</b></article>
    <article>双缺项回放<b>{len(report["masks"])} 次</b></article><article>人为冲突并遮掉一路<b>{5 * n} 次</b></article></div>
    <section><h2>01　同一表象，两种输入</h2>
    <p>对内的指令、位移、保护状态、扫描和参数摘要完全相同。下表为两个探测时刻的帧龄，单位毫秒。入口依据来自已核验的仿真注入序列。</p>
    {"".join(pair_table(cases, p) for p in pairs)}
    <aside>缺少入口时保留两种解释。{NEED["ingress"]}。下游出现过期帧本身不能证明适配器有缺陷。</aside></section>
    <section><h2>02　缺两项时，怎样安排补采？</h2>
    <div class="scroll"><table><tr><th>策略</th><th>补采轮次</th><th>来源项</th><th>多取入口</th><th>最终错误</th></tr>{batches}</table></div>
    <p>穷举五类来源中缺两项的组合。每轮从同一次归档恢复所请求项。轮次只能衡量模拟交接次数，不能换算为现场节时。</p></section>
    <section><h2>03　反馈与控制冲突时，是否还要等补采？</h2>
    <div class="scroll"><table><tr><th>策略</th><th>完整组匹配</th><th>可见冲突识别</th><th>反馈隐藏时暂缓</th><th>无依据定论</th></tr>{conflicts}</table></div>
    <p>仅在派生数据中反转位移，再依次遮掉一个来源。条件规则先检查指令与位移，增强规则再检查保护状态与位移。规划器检查剩余解释是否相容。冲突仅说明不符合本实验条件。</p></section>
    {inventory(report["public"])}
    <section><h2>04　逐组追查</h2>{"".join(reading(r) for r in cases)}</section>
    <footer>仿真注入与缺项测试不计入实车验收。两次探测不能替代完整的车辆动态、停车距离或安全验证。</footer></main></html>"""


CSS = """
.scroll{overflow-x:auto}table{width:100%;border-collapse:collapse;white-space:nowrap;text-align:left;font-variant-numeric:tabular-nums}
td,th{padding:10px;border-bottom:1px solid #e3eaf1}th{font-weight:550}tr:first-child th{color:#31526b}
aside{margin:16px 0 0;background:#eef8f5;border-left:3px solid #218978;padding:14px}
h2{font-size:20px;margin:0 0 14px}h3{margin:20px 0 6px;font-size:16px;color:#096c63}
summary{cursor:pointer;color:#185894;padding:12px 0}details{overflow-wrap:anywhere;border-top:1px solid #e3eaf1}
@media(max-width:650px){main{padding:12px}h1{font-size:24px}.grid{grid-template-columns:1fr 1fr}}
"""

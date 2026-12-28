"""Standalone engineer handoff. Never inject repository text into HTML."""

from html import escape

from evals.retention_view import STYLE

CHECKS = {
    "pair_input_output": (
        "核对发布前后的同一帧",
        "同时采集原始扫描和输出扫描。用帧标识、载荷及接收顺序配对。若入口时间已重复则继续向上游查。",
    ),
    "inspect_upstream": (
        "向上游排查重复时间戳",
        "所选发布路径透传采集时间。核对输入话题、驱动时间戳和时钟域。不要仅凭其他文件中存在缓存就修改发布器。",
    ),
    "resolve_source": (
        "补齐调用路径",
        "核对下方断点的实际导入目标和部署源码。动态分派或越界依赖须人工确认。",
    ),
    "collect_scan_history": (
        "补采故障窗口的扫描历史",
        "缺少同一过期判定引用的连续重复扫描。先确认时间基准、监控来源与扫描序列。",
    ),
    "confirm_deployment": (
        "先核对部署版本",
        "读回中声明的版本或提交存在冲突。已停止源码追踪。请取得故障时部署清单和对应提交。",
    ),
}
FINDINGS = {
    "missing_module": "所选提交缺少该文件",
    "follow": "调用导入函数",
    "frame_cache": "按坐标系名称缓存首次时间戳",
    "passthrough": "透传采集时间",
    "cycle": "模块重复或循环",
    "outside_selection": "目标未获授权",
    "unresolved_import": "导入目标未解析",
    "depth_limit": "达到三文件上限",
    "unsupported": "暂不支持或无法唯一定位",
}


def ms(value):
    if value is None:
        return "未知"
    return f"{int(value) / 1_000_000:g} ms"


def render(report):
    scan = report["scan"]
    cfg = report["configuration"]
    title, action = CHECKS[report["next_check"]]
    parts = [
        f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';base-uri 'none'">
<title>跨文件停车调查 · Nav2 Triage</title><style>{STYLE}
main{{overflow-wrap:anywhere}}header{{border-top:4px solid #096c63;padding-top:16px}}
h2{{font-size:18px;margin:0 0 12px}}code{{color:#2d5973}}.lead{{border-left:4px solid #bf7316}}
</style><main><header><small>NAV2 TRIAGE　 /　 EA-015　 /　 只读调查</small>
<h1>{title}</h1>{action}<p><small>{escape(report["incident"])}　·　Git {report["commit"]}</small></p></header>
<div class="grid"><article>判定时帧龄<b>{ms(scan["age_ns"])}</b></article>
<article>工单阈值<b>{ms(scan["timeout_ns"])}</b></article>
<article>启动声明阈值<b>{ms(cfg["timeout_ns"])}</b></article>
<article>读取源码 / 授权范围<b>{report["files_read"]} / {len(report["allowed_modules"])}</b></article></div>
<section class="lead"><h2>01　录制证据与参数覆盖</h2>"""
    ]
    if cfg["masking"]:
        parts.append(
            "<strong>按启动文件复算会把过期帧判为有效。放宽阈值可以掩盖现象。尚无证据证明已修复输入时间。</strong>"
        )
    elif not cfg["comparable"]:
        parts.append("两份参数无法绑定到同一观测。请核对启用来源和时钟。")
    else:
        parts.append("本次对照未发现阈值放宽使过期帧变为有效的现象。")
    parts.append(
        f"<p>观测话题 <code>{escape(scan['topic'] or '未知')}</code>　监控参数 <code>{escape(cfg['key'] or '未知')}</code></p>"
    )
    for row in scan["pair"]:
        parts.append(
            f'<div class="line">接收 {ms(row["log_ns"])}　帧戳 {ms(row["stamp_ns"])}<small>{row["id"][:16]}</small></div>'
        )
    for d in cfg["definitions"]:
        parts.append(
            f'<div class="line"><code>{escape(d["file"])} · L{d["line"]}</code>启动引用 L{d["launch_line"]}　{escape(d["literal"])} s</div>'
        )
    rt = cfg["readback"]
    if rt:
        parts.append(
            f"<p>读回 {ms(rt['observed_ns'])}　提交 {escape(rt['commit'])}　版本 {escape(rt['version'])}　时间关系 {escape(rt['timing'])}</p>"
        )
    parts.append(
        "<small>启动声明和单次读回均不能独立证明故障瞬间使用了该值。</small></section><section><h2>02　发布路径与取证断点</h2>"
    )
    for h in report["chain"]:
        parts.append(
            f'<div class="line"><code>{escape(h["file"])} · L{h["line"] or "?"}　{escape(h["symbol"])}</code><strong>{FINDINGS[h["finding"]]}</strong></div>'
        )
        if h["publish_line"]:
            parts.append(
                f"<p>静态订阅 L{h['subscription_line']}　<code>{escape(h['input_topic'])} → {escape(scan['topic'])}</code>　请核实运行时重映射。</p>"
            )
            parts.append(f"<small>发布 L{h['publish_line']}　</small>")
        if h["next_module"]:
            parts.append(
                f"<small>导入 L{h['import_line']} → {escape(h['next_module'])}.{escape(h['next_symbol'])}</small>"
            )
    if not report["chain"]:
        parts.append("此工单未进入源码追踪。")
    parts.append(f"""</section><section><h2>03　规则对照与核验</h2>
<div class="line">原单文件索引<code>{escape(report["single_file"])}</code></div>
<div class="line">结构规则复核<span>{CHECKS[report["structural_rule"]["next_check"]][0]} · {report["structural_rule"]["files"]} 个源码文件</span></div>
<div class="line">本地规划器<span>{title} · {len(report["receipts"])} 次工具调用</span></div>
<p>规划器和规则共用静态解析器。这里只统计追踪涉及的 Python 源码。未测量人工用时或模型收益。</p>
<a href="inquiry.json">调查记录与证据引用</a>　<a href="launch.json">启动配置解析</a></section>
<footer>分析仅覆盖所选 Git 快照的受支持语法。未运行工程。调查建议不能证明唯一根因或授权部署。</footer></main></html>""")
    return "".join(parts).encode()

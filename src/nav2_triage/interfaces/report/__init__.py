"""Single-file delivery. The only executable content is the packaged viewer."""

from base64 import b64encode
from hashlib import sha256
from html import escape
from importlib.resources import files
from pathlib import Path

from nav2_triage.application.ports import InputError
from nav2_triage.application.report import Report


def _asset(name: str) -> str:
    return files(__package__).joinpath(name).read_text(encoding="utf-8")


def _hash(source: str) -> str:
    return "'sha256-" + b64encode(sha256(source.encode()).digest()).decode("ascii") + "'"


def _shell(report: Report) -> str:
    shell = _asset("shell.html")
    source = report.capture
    if not source:
        return shell
    mode = "离线回放" if source.mode == "offline_replay" else "ROS 2 现场采集"
    state = "录制已完成" if source.state == "completed" else "部分证据"
    if source.origin == "recovery":
        state = "中断恢复 · 部分证据"
    flags = " · ".join(escape(x) for x in source.findings)
    comparison = ""
    if report.field_check and source.field_context:
        check = report.field_check
        ref = source.field_context.reference
        outcome = {
            "agrees": "一致",
            "conflicts": "存在冲突",
            "insufficient": "证据不足",
            "unreferenced": "未提供对照",
        }[check.comparison]
        motion = {"moving": "持续运动", "stopped": "运动后停车", "unknown": "无法判定"}
        comparison = f"<br>事件窗口 {check.event_messages} 条 · 前置记录 {check.history_messages} 条 · 里程计 {motion[check.odometry]}"
        if ref:
            comparison += f" · {ref.source} / {escape(ref.reference_id)} {motion[ref.motion]}"
        comparison += (
            f"<br>运动现象对照 · {outcome}。对照只涉及运动现象。根因及实车验收需另行核实。"
        )
        if check.cautions:
            comparison += "<br>复核限制　" + escape(" · ".join(check.cautions))
    note = (
        '<aside class="audit-issue" aria-label="采集来源"><div>'
        f"<strong>{mode} · {state} · {source.messages} 条消息</strong>"
        f"<br>ZIP SHA-256 <code>{source.archive_sha256}</code>"
        + (f"<br>采集提示　{flags}" if flags else "")
        + comparison
        + "</div></aside>"
    )
    return shell.replace('<section id="intro">', note + '<section id="intro">', 1)


def render_report(report: Report) -> str:
    parts = (
        "core",
        "signals",
        "configuration",
        "transforms",
        "planning",
        "findings",
        "views",
        "runtime",
        "app",
    )
    script = "\n".join(_asset(f"{part}.js") for part in parts)
    css = _asset("style.css")
    policy = (
        "default-src 'none'; base-uri 'none'; form-action 'none'; "
        f"script-src {_hash(script)}; style-src {_hash(css)}"
    )
    # Prevent end tags and HTML tokenizer state changes, even in non-executable script data.
    data = report.model_dump_json().translate(
        str.maketrans({"<": r"\u003c", ">": r"\u003e", "&": r"\u0026"})
    )
    return (
        '<!doctype html>\n<html lang="zh-CN"><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{policy}">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>Nav2 Triage · 诊断报告</title>"
        f"<style>{css}</style></head><body>{_shell(report)}"
        f'<script type="application/json" id="report-data">{data}</script>'
        f"<script>{script}</script></body></html>\n"
    )


def save_report(path: Path, report: Report) -> None:
    save_html(path, render_report(report))


def save_html(path: Path, html: str) -> None:
    if path.suffix.lower() != ".html":
        raise InputError("invalid_output", "Choose an .html file")
    content = html.encode("utf-8")
    try:
        with path.open("xb") as output:
            output.write(content)
    except FileExistsError as exc:
        raise InputError(
            "output_exists", "Choose a new file. Existing files are preserved"
        ) from exc
    except OSError as exc:
        raise OSError("Could not save HTML report") from exc

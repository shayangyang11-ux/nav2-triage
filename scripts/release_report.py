"""Render an offline, self-contained record of the drills shipped in an inspected archive."""

import argparse
import json
from hashlib import sha256
from html import escape
from pathlib import Path
from string import Template
from zipfile import ZipFile

from build_preview import verify


def render(path: Path) -> str:
    verify(path)
    with ZipFile(path) as bundle:
        source = "validation/acceptance.json"
        if source not in bundle.namelist():
            source = "demo/" + source
        raw = bundle.read(source)
    record = json.loads(raw)
    required = {
        "v2_rollback",
        "v3_rollback",
        "restart_and_sse",
        "restart_at_limit",
        "handoff_and_restore",
    }
    rows = record["checks"]
    has_capture = any(r["name"] == "capture_review" for r in rows)
    if has_capture:
        required.add("capture_review")
    if (
        record["schema"] != "workbench-acceptance/v1"
        or not record["passed"]
        or not record["synthetic"]
        or len(rows) != len(required)
        or {row["name"] for row in rows if row["passed"]} != required
    ):
        raise ValueError("Expected a successful NT-012 acceptance record")
    facts = {r["name"]: r["facts"] for r in rows}
    field = facts.get("capture_review")
    timing = field.get("timing") if field else None
    guard = field.get("sandbox") if field else None
    desk = field.get("experiment_http") if field else None
    gate = field.get("timing_regression") if field else None
    bench = field.get("simulation_review") if field else None
    if bench is not None and (
        bench["origin"] != "synthetic" or bench["recordings"] != 8 or bench["probes"] != 16
    ):
        raise ValueError("Unexpected simulation recording evidence")
    if gate is not None and (gate["scenarios"] != 6 or gate["reference"] != "0.1.0.dev27"):
        raise ValueError("Unexpected scan regression reference")
    if desk is not None and desk != {"ticks": 41, "stale_rejected": True, "plot_verified": True}:
        raise ValueError("Unexpected workbench experiment facts")
    if guard is not None and (
        guard["backend"] not in ("windows_job", "linux_rlimit")
        or guard["memory_mib"] != 128
        or guard["cpu_seconds"] != 2
        or guard["network_isolated"] is not False
        or guard["parent_exit_cleanup"] is not True
    ):
        raise ValueError("Unexpected timing execution policy")
    if timing is not None and (
        timing["scope"] != "timing_model_only"
        or timing["ticks"] != 81
        or timing["recent_arrival_stale_ticks"] != 49
        or timing["arrival_gap_ticks"] != 0
    ):
        raise ValueError("Unexpected synthetic timing experiment")
    if has_capture and (
        not field
        or field["site_status"] != "blocked"
        or field["eligible"] != 0
        or "offline_replay" not in field["blockers"]
    ):
        raise ValueError("Expected the synthetic site review to remain blocked")
    ok, stop = facts["restart_and_sse"], facts["restart_at_limit"]
    case = facts["handoff_and_restore"]
    if (
        ok["status"] != "completed"
        or stop["terminal_code"] != "tool_limit"
        or not case["restore_verified"]
    ):
        raise ValueError("Missing verification evidence")
    values = {
        "count": len(required),
        "field": (
            f"合成证据包共 {field['messages']} 条消息。里程计在 {int(field['onset_ns']) // 1000000} ms 记录停车。回放样例计入实车验收 0 项。"
            + ("时间模型的 81 个检查点中有 49 个消息时间戳过旧。到达超时 0 个。" if timing else "")
            + (
                f"已验证 {guard['backend']} 启动路径。128 MiB · CPU 2 s · Agent 只读。"
                if guard
                else ""
            )
            + ("实验接口通过审批、执行、旧请求拦截和双曲线回查。" if desk else "")
            + ("扫描时效回归已对照 dev27 通过六个合成场景。" if gate else "")
            + ("复跑 dev28 并核对 8 份合成录制的 16 个检查点。" if bench else "")
            if field
            else "旧版未包含采集证据包演练。"
        ),
        "build": record["build"],
        "python": record["python"],
        "date": record["finished_utc"][:19].replace("T", " "),
        "platform": record["platform"],
        "archive": path.name,
        "digest": sha256(path.read_bytes()).hexdigest(),
        "source": source,
        "raw": json.dumps(record, ensure_ascii=False, indent=2),
        "first": case["records"][0],
        "second": case["records"][1],
        "items": case["capture_items"],
        "cid": case["case_id"][:8].upper(),
        "left": case["left"][:8].upper(),
        "right": case["right"][:8].upper(),
        "log": int(case["log_ns"]) // 1000000,
        "code": case["decision"]["reason"],
    }
    for key, data in (("ok", ok), ("stop", stop)):
        for field in (
            "fixture",
            "disconnect_seq",
            "crash_seq",
            "replayed_events",
            "final_seq",
            "executions",
            "token_budget",
        ):
            values[key + "_" + field] = data[field]
    template = Template(Path(__file__).with_name("release_report.html").read_text("utf-8"))
    return template.substitute({k: escape(str(v)) for k, v in values.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    arg = parser.parse_args()
    page = render(arg.archive)
    target = arg.archive.with_suffix(".html")
    target.write_text(page, encoding="utf-8")
    print(target.name)

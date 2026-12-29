"""Render an offline, self-contained record of the drills shipped in an inspected archive."""

import argparse
import json
import re
from hashlib import sha256
from html import escape
from pathlib import Path
from string import Template
from zipfile import ZipFile

if __package__:
    from scripts import p2_receipt
    from scripts.build_preview import verify
else:
    import p2_receipt
    from build_preview import verify

REHEARSAL = "demo/validation/rehearsal.json"


def p2_summary(bundle: ZipFile, build: str) -> str:
    prefix = "demo/p2/"
    name = prefix + "receipt.json"
    if name not in bundle.namelist():
        legacy = re.fullmatch(r"0\.1\.0\.dev(\d+)", build)
        if any(n.endswith(".whl") for n in bundle.namelist()) and not (
            legacy and int(legacy[1]) < 78
        ):
            raise ValueError("Missing P2 acceptance receipt")
        return "此归档未附 P2 离线验收回执。"
    try:
        record = json.loads(bundle.read(name))
        p2_receipt.validate(record, build, lambda path: bundle.read(prefix + path))
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError("Incomplete P2 evidence") from exc
    return (
        "MCAP 接入和合成 DB3 配对已复核。同戳变速未丢失。三份相同底盘输出的录制给出三种上游线索。"
        "两步前瞻验证了 45 个遮挡组合中的 43 个。使用隔离实验摘要的六项调查均通过本地规则复核。"
        "固定顺序取证 18 次、增强规则 15 次。详见解压后的 demo/p2/index.html。"
        "本次构建未重跑 ROS、第三方数据或在线模型。"
    )


def rehearsal_summary(bundle: ZipFile, build: str) -> str:
    """Check the synthetic case, independently of the workbench recovery drills."""
    wheels = [n for n in bundle.namelist() if "/" not in n and n.endswith(".whl")]
    if wheels and wheels != [f"nav2_triage-{build}-py3-none-any.whl"]:
        raise ValueError("Acceptance version does not match the packaged wheel")
    if REHEARSAL not in bundle.namelist():
        legacy = re.fullmatch(r"0\.1\.0\.dev(\d+)", build)
        if wheels and not (legacy and int(legacy[1]) < 66):
            raise ValueError("Missing case rehearsal receipt")
        return "此归档未附工程调查回执。无法核对部署冲突和版本回归。"
    data = json.loads(bundle.read(REHEARSAL))
    a, b = (data["inquiry"][key] for key in ("primary", "comparison"))
    event = a["event"]
    failures = data["failed_checks"]
    if (
        data["protocol"] != "case-rehearsal/v1"
        or data["scope"] != "synthetic_offline"
        or data["conflict_blocked"] is not True
        or not all(
            a[key] and a[key] == b[key]
            for key in ("input_sha256", "recording_sha256", "commit", "event")
        )
        or a["next_check"] != "pair_input_output"
        or not a["site"]
        or a["site"]["file"]["path"] != "src/scan_bridge.py"
        or a["site"]["stamp_line"] != 17
        or b["commit_match"] != "conflict"
        or not b["observed_commit"]
        or b["observed_commit"] == b["commit"]
        or b["next_check"] != "confirm_deployment"
        or b["tools"] != []
        or b["path"] != []
        or b["site"] is not None
        or event["age_ns"] != "585000000"
        or event["timeout_ns"] != "500000000"
        or failures != {"relay_v2": 0, "freeze_v2": 6, "retime_v2": 2}
        or any(type(n) is not int for n in failures.values())
    ):
        raise ValueError("Unexpected case rehearsal evidence")
    return (
        "帧龄 585 ms 超过 500 ms 阈值。静态候选位于 "
        f"{a['site']['file']['path']} 第 {a['site']['stamp_line']} 行。仍需对照发布前后的帧。"
        "冲突的部署读回阻止了源码追查和补丁准备。"
        "本次构建复核了三个版本的历史回执。"
        + "、".join(
            f"{key} 有 {failures[key]} 项未通过" for key in ("relay_v2", "freeze_v2", "retime_v2")
        )
        + "。未重新运行仿真。"
    )


def render(path: Path) -> str:
    verify(path)
    with ZipFile(path) as bundle:
        source = "validation/acceptance.json"
        if source not in bundle.namelist():
            source = "demo/" + source
        record = json.loads(bundle.read(source))
        rehearsal = rehearsal_summary(bundle, record["build"])
        p2 = p2_summary(bundle, record["build"])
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
        "p2": p2,
        "rehearsal": rehearsal,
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

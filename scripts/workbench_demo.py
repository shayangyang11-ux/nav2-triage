"""Create an independent synthetic handoff with two real investigations, then serve it."""

# ruff: noqa: RUF001
import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from nav2_triage.application.workbench.reviews import Submit, compare, submit
from nav2_triage.bootstrap import local_runtime, main
from nav2_triage.domain.cases import Assessment, Handoff

ROOT = Path(__file__).resolve().parents[1]
DB = "workbench.sqlite"


def investigate(runtime, cid, key):
    queue = runtime.queue
    current = queue.detail(cid)
    admitted = queue.admit("start", current.current_revision_id, current.case.version, key, None)
    dispatch = queue.claim()
    if not dispatch or dispatch.job.job_id != admitted.job_id:
        raise RuntimeError("Expected a single demo job")
    runtime.execute(dispatch)
    job = queue.get_job(admitted.job_id)
    if job.status != "completed" or not job.run_id:
        raise RuntimeError(f"Demo investigation failed ({job.error_code})")
    return job.run_id


def seed(db: Path):
    runtime = local_runtime(db)
    with runtime.queue.owner(False):
        case = runtime.bench.create(
            ROOT / "examples/investigation/tf.json", "AMR-01 · 导航执行中，底盘输出突然归零（合成）"
        )
        cid = case.case_id
        left = investigate(runtime, cid, "initial")
        report = runtime.bench.report(cid, left, runtime.archive(None))
        log = next(
            e
            for e in report.snapshot.evidence
            if e.role == "rosout" and e.sample.log_ns == "1992000000"
        )
        request = submit(
            runtime,
            cid,
            runtime.queue.detail(cid).case.version,
            "review",
            Submit(
                run_id=left,
                actor="现场复核员（演示）",
                action="collect",
                reason="控制输出已归零。请补充 TF、查询时刻和节点参数，核对无效源提示。",
                evidence_ids=[log.evidence_id],
            ),
        )
        if not request.plan:
            raise RuntimeError("Missing capture plan")
        notes = {
            "tf": "变换记录覆盖查询两侧，节点接收情况仍待核查。",
            "tf_static": "包含启动阶段的静态变换。",
            "monitor": "存在无效源状态记录。",
            "observation": "录制中可回查激光扫描。",
            "rosout": "保留了节点日志，尚缺调用返回值。",
        }
        runtime.bench.append(
            cid,
            request.version,
            ROOT / "examples/transforms/covered.json",
            relation="supplement",
            source_run_id=left,
            reason="补充变换与配置快照，核查录制侧可计算性。",
            handoff=Handoff(
                actor="采集员（演示）",
                review_version=request.version,
                items=tuple(
                    Assessment(item=i, status="covered", reason=notes[s.role])
                    for i, s in enumerate(request.plan.streams)
                ),
            ),
        )
        right = investigate(runtime, cid, "supplement")
        pair = compare(runtime, cid, left, right)
        if (
            pair.comparable
            or pair.right.transform != "available"
            or pair.left.decision != pair.right.decision
            or runtime.queue.detail(cid).workflow != "review"
        ):
            raise RuntimeError("Unexpected diagnosis or review state")
        return {"case_id": cid, "left": left, "right": right, "log": log.evidence_id}


def prepare(folder: Path):
    if folder.exists():
        raise FileExistsError("Select an unused demo directory")
    folder.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder.parent) as temp:
        stage = Path(temp) / "demo"
        stage.mkdir()
        ticket = seed(stage / DB)
        (stage / "demo.json").write_text(json.dumps(ticket, indent=2) + "\n", encoding="utf-8")
        stage.rename(folder)
    return ticket


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    folder = args.output.resolve()
    if not folder.exists() or not args.serve:
        print(json.dumps(prepare(folder)), flush=True)
    elif not (folder / DB).is_file() or not (folder / "demo.json").is_file():
        raise SystemExit("Incomplete demo workspace. Choose a fresh --output folder.")
    if args.serve:
        sys.argv = ["nav2-triage", "serve", "--db", str(folder / DB), "--port", str(args.port)]
        raise SystemExit(main())

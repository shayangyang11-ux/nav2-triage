import { useState } from "react";
import {
  Search,
  RotateCw,
  ChevronRight,
  FolderOpen,
  UploadCloud,
} from "lucide-react";
import { useCases, useJobs, refresh } from "../shared/api";
import { Status, ErrorBox, Empty, Loading } from "../shared/ui";
import { date, cid, short, stateNames } from "../shared/labels";

export function List({ jobs, upload }: { jobs: boolean; upload: () => void }) {
  const cases = useCases(),
    list = useJobs();
  const [search, set] = useState(""),
    [filter, select] = useState("");
  if (cases.error || list.error)
    return <ErrorBox error={cases.error || list.error} retry={refresh} />;
  if (!cases.data || !list.data) return <Loading />;
  const rows = jobs
    ? list.data.jobs.map((j) => ({
        id: j.job_id,
        title:
          cases.data.cases.find((c) => c.case_id === j.case_id)?.title ||
          cid(j.case_id),
        state: j.status,
        task: "",
        info: j.operation === "start" ? "发起调查" : "断点恢复",
        time: j.updated_utc,
        href: "#/cases/" + j.case_id + "?view=steps&run=" + (j.run_id || ""),
      }))
    : cases.data.cases.map((c) => ({
        id: c.case_id,
        title: c.title,
        state: c.workflow,
        task: list.data.jobs.find((j) => j.case_id === c.case_id)?.status || "",
        info: c.revisions + " 版资料 · " + (c.device_id || "未声明设备"),
        time: c.updated_utc,
        href: "#/cases/" + c.case_id,
      }));
  const filtered = rows.filter(
    (r) =>
      (!filter ||
        filter === (r.state || "none") ||
        (filter === "interrupted" && r.task === "interrupted")) &&
      (r.title + " " + cid(r.id) + " " + r.info)
        .toLowerCase()
        .includes(search.trim().toLowerCase()),
  );
  return (
    <>
      <h1>{jobs ? "调查运行记录" : "调查工单"}</h1>
      <div className="toolbar line">
        <div className="row">
          <label className="search">
            <Search size={16} />
            <input
              value={search}
              placeholder="搜索标题、编号或设备"
              onChange={(e) => set(e.target.value)}
            />
          </label>
          <select
            aria-label="筛选状态"
            value={filter}
            onChange={(e) => select(e.target.value)}
          >
            <option value="">全部状态</option>
            {!jobs && rows.some((r) => r.task === "interrupted") && (
              <option value="interrupted">待恢复</option>
            )}
            {[...new Set(rows.map((r) => r.state))].map((s) => (
              <option key={s} value={s || "none"}>
                {stateNames[s] || "无服务记录"}
              </option>
            ))}
          </select>
        </div>
        <button onClick={refresh}>
          <RotateCw size={14} />
          刷新
        </button>
      </div>
      <section className="card">
        <div className="listing th">
          <span>{jobs ? "任务" : "工单"}编号</span>
          <span>工单标题</span>
          <span>{jobs ? "操作" : "资料与设备"}</span>
          <span>{jobs ? "状态" : "工单状态"}</span>
          <span>更新时间</span>
        </div>
        {filtered.map((r) => (
          <a key={r.id} className="listing" href={r.href}>
            <code>{jobs ? short(r.id) : cid(r.id)}</code>
            <b>
              {r.title}{" "}
              {["queued", "running", "preflight", "interrupted"].includes(
                r.task,
              ) && <Status state={r.task} />}
            </b>
            <span>{r.info}</span>
            <span>{r.state ? <Status state={r.state} /> : "—"}</span>
            <time>{date(r.time)}</time>
            <ChevronRight size={16} />
          </a>
        ))}
        {!filtered.length && (
          <Empty>
            <FolderOpen size={36} />
            <h2>
              {rows.length
                ? "未找到匹配记录"
                : jobs
                  ? "暂无服务任务"
                  : "导入第一份停车录制"}
            </h2>
            {!rows.length && !jobs && (
              <>
                <p>准备事件清单和 MCAP 录制，可按清单附加参数快照。</p>
                <button className="primary" onClick={upload}>
                  <UploadCloud size={16} />
                  导入资料
                </button>
              </>
            )}
          </Empty>
        )}
        <div className="pad muted">
          显示 {filtered.length} 条 · 最近 200 条记录
        </div>
      </section>
    </>
  );
}

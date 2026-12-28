import { ShieldCheck } from "lucide-react";
import type { S } from "../../shared/api";
import { CopyButton } from "../../shared/ui";

export type Job = S["Experiment"];
export const states: Record<Job["status"], string> = {
  queued: "已批准 · 待启动",
  running: "运行中",
  cancelling: "取消中",
  cancelled: "已取消",
  interrupted: "已中断",
  completed: "已完成",
  failed: "未通过",
  timed_out: "执行超时",
};
export const live = (job?: Job) =>
  job?.status === "running" || job?.status === "cancelling";
export const ms = (ns: string) => Number(ns) / 1e6;
const tools: Record<string, string> = {
  preview_scan_freshness: "扫描时效建议",
  inspect_execution_limits: "执行限额",
  inspect_timing_result: "时效结果",
  inspect_repeat_control: "重复时间戳对照",
  inspect_timing_patterns: "超时现象分解",
  inspect_hypothesis_review: "假设复核",
};
export function Flag({ job }: { job: Job }) {
  return (
    <span className={"xp-flag xp-" + job.status}>{states[job.status]}</span>
  );
}

export function Guard({
  plan,
  digest,
  review,
}: {
  plan: S["Plan"];
  digest: string;
  review: S["ExperimentReview"];
}) {
  const engine = plan.engine,
    g = engine.sandbox;
  return (
    <div className="xp-guard">
      <h2>
        <ShieldCheck />
        执行范围
      </h2>
      <div className="xp-grid">
        <span>
          执行器
          <b>
            {g?.backend === "windows_job"
              ? "Windows Job"
              : g
                ? "Linux rlimit"
                : "旧版记录"}
          </b>
        </span>
        <span>
          进程内存<b>{g ? g.memory_mib + " MiB" : "未记录"}</b>
        </span>
        <span>
          CPU 时间<b>{g ? g.cpu_seconds + " s" : "未记录"}</b>
        </span>
        <span>
          墙钟时间<b>{engine.wall_ms / 1000} s</b>
        </span>
      </div>
      <p>
        仅运行随包提供的本地时间模型。不会连接机器人或调用云端模型。未启用系统级网络隔离。
      </p>
      <details>
        <summary>Agent 只读工具与计划摘要</summary>
        <div className="xp-tool-list">
          {review.tools.map((t) => (
            <div key={t.name}>
              <b>{tools[t.name] || t.name}</b> · {t.permission}
              <div>
                {review.results[t.name]?.facts.map((f) => (
                  <code key={f.name}>
                    {f.name}={f.value}
                  </code>
                ))}
              </div>
            </div>
          ))}
        </div>
        <div className="row">
          计划 SHA-256 <CopyButton text={digest}>复制摘要</CopyButton>
        </div>
        <code>{digest}</code>
        <p>
          调查 {plan.request.run_id} · 工单版本 {plan.request.version}
        </p>
      </details>
    </div>
  );
}

export function Metrics({ items }: { items: [string, string][] }) {
  return (
    <div className="xp-grid xp-metrics">
      {items.map(([label, value]) => (
        <span key={label}>
          {label}
          <strong>{value}</strong>
        </span>
      ))}
    </div>
  );
}

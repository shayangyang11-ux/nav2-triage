import { useQuery, useMutation } from "@tanstack/react-query";
import { Play, RefreshCcw, Timer, X } from "lucide-react";
import { api, client, message, type S } from "../../shared/api";
import { date, short } from "../../shared/labels";
import { CopyButton, ErrorBox, Loading } from "../../shared/ui";
import { Guard, Flag, states, live, type Job } from "./presentation";
import Outcome from "./Outcome";

type Action = S["ExperimentPanel"]["operations"][number];

export default function Receipt({
  path,
  identity,
  offline,
  version,
}: {
  path: string;
  identity: string;
  offline: boolean;
  version: number;
}) {
  const url = path + "/" + identity;
  const key = ["experiment-panel", url];
  function sync() {
    void client.invalidateQueries({ queryKey: key });
    void client.invalidateQueries({ queryKey: ["experiment-history", path] });
  }
  const act = ({ op, job }: { op: Action; job: Job }) =>
    api<Job>(url + "/" + op, {
      method: "POST",
      headers: {
        "If-Match": '"' + job.events.length + '"',
        "X-Plan-SHA256": job.plan_sha256,
      },
    });
  const start = useMutation({ mutationFn: act, onSettled: sync });
  const change = useMutation({ mutationFn: act, onSettled: sync });
  const panel = useQuery({
    queryKey: key,
    queryFn: () => api<S["ExperimentPanel"]>(url),
    staleTime: 0,
    refetchInterval: (q) =>
      start.isPending || live(q.state.data?.experiment)
        ? 400
        : q.state.data?.experiment.status === "queued"
          ? 3500
          : false,
  });
  const job = panel.data?.experiment;
  if (!job || !panel.data)
    return panel.error ? (
      <ErrorBox error={panel.error} retry={panel.refetch} />
    ) : (
      <Loading />
    );
  const { operations, attempt_limit } = panel.data;
  const launch = operations.find((op) => op === "run" || op === "resume");
  const blocked = offline || !!panel.error || change.isPending;
  const error = change.error || start.error || panel.error;
  const issue = job.events.at(-1)?.issue;
  return (
    <section className="card xp-body">
      <div className="line">
        <h2>
          <Timer />
          扫描消息时效检查 <Flag job={job} />
        </h2>
        <CopyButton label="复制实验编号" text={identity}>
          {short(identity)}
        </CopyButton>
      </div>
      <div className="xp-meta row">
        工单 v{job.plan.request.version} · {job.plan.scan_count} 条扫描 · 步长{" "}
        {job.plan.request.tick_ms} ms · 已执行 {job.attempts} / {attempt_limit}{" "}
        次
      </div>
      {version !== job.plan.request.version && (
        <div className="xp-note">
          工单版本已更新。本实验仍使用批准时的输入和配置。
        </div>
      )}
      {job.result ? (
        <Outcome
          path={url}
          job={job}
          feedback={panel.data.feedback}
          navigation={panel.data.navigation}
          offline={offline}
          patterns={panel.data.patterns}
          comparison={panel.data.comparison}
        />
      ) : (
        <>
          <div className="xp-foot line" role="status">
            <span>
              {issue
                ? message(issue)
                : launch === "run"
                  ? "计划已冻结，等待操作员启动。"
                  : live(job)
                    ? "正在同步执行状态，离开页面不会取消实验。"
                    : "本次实验已结束，没有发布结果。"}
            </span>
            <div className="row">
              {operations.includes("recover") && !start.isPending && (
                <button
                  disabled={blocked}
                  title="检查原执行进程是否仍在运行，不会重新派发"
                  onClick={() => change.mutate({ op: "recover", job })}
                >
                  <RefreshCcw size={14} />
                  核对中断
                </button>
              )}
              {operations.includes("cancel") && (
                <button
                  disabled={blocked || (start.isPending && !live(job))}
                  onClick={() => {
                    if (confirm("取消后本次实验无法继续，确认取消？"))
                      change.mutate({ op: "cancel", job });
                  }}
                >
                  <X size={15} />
                  取消实验
                </button>
              )}
              {launch && (
                <button
                  className="primary"
                  disabled={blocked || start.isPending}
                  onClick={() => {
                    change.reset();
                    start.mutate({
                      op: launch,
                      job,
                    });
                  }}
                >
                  <Play size={15} />
                  {start.isPending
                    ? "正在启动…"
                    : launch === "run"
                      ? "启动实验"
                      : "恢复实验"}
                </button>
              )}
            </div>
          </div>
          {job.status === "interrupted" && (
            <p>
              {!operations.includes("resume")
                ? "已达尝试上限，请取消后新建实验。"
                : "恢复会从冻结输入重新计算，消耗一次执行机会。"}
            </p>
          )}
        </>
      )}
      {error && (
        <ErrorBox
          error={error}
          retry={() => {
            start.reset();
            change.reset();
            sync();
          }}
        />
      )}
      <ol className="xp-events">
        {job.events.map((e, i) => (
          <li key={i}>
            <b>{states[e.status]}</b>
            <small>{date(e.utc)}</small>
            {e.issue && <small>{message(e.issue)}</small>}
          </li>
        ))}
      </ol>
      <Guard
        plan={job.plan}
        digest={job.plan_sha256}
        review={panel.data.review}
      />
    </section>
  );
}

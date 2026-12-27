import { useQuery, useMutation } from "@tanstack/react-query";
import {
  ArrowRight,
  ExternalLink,
  FlaskConical,
  Pause,
  Play,
  Square,
} from "lucide-react";
import { api, message, type S } from "../shared/api";
import NavigationAdvisor, { alternate } from "./NavigationAdvisor";
import { ErrorBox } from "../shared/ui";

const labels: Record<S["State"], string> = {
  planning: "正在规划",
  needs_evidence: "等待补采",
  queued: "等待执行",
  running: "仿真中",
  pausing: "正在暂停",
  paused: "已暂停",
  cancelling: "正在取消",
  cancelled: "已取消",
  completed: "复核完成",
  failed: "执行失败",
};
const reasons: Record<S["Finding"]["reason"], string> = {
  latency_tracks_threshold:
    "两种故障的响应变化均符合预期。下一步核对设备端的原始时间戳。",
  latency_mismatch: "响应变化偏离预期。请复核其他观测源和坐标变换。",
  environment_changed: "两轮运行环境或其他参数有变化。请在相同版本下重做对照。",
  mission_regression: "导航验收未通过。请先检查各轮的停车、恢复及位移证据。",
};
const signed = (ms: number) => (ms > 0 ? "+" : "") + ms + " ms";
type Command = "guide" | "approve" | "pause" | "resume" | "cancel";

export default function NavigationLab({
  path,
  offline,
}: {
  path: string;
  offline: boolean;
}) {
  const url = path + "/navigation";
  const query = useQuery({
    queryKey: ["navigation", url],
    queryFn: () => api<S["CampaignView"]>(url),
    staleTime: 0,
    refetchInterval: ({ state }) =>
      state.error
        ? false
        : ["planning", "queued", "running", "pausing", "cancelling"].includes(
              state.data?.job?.state ?? "",
            )
          ? 1000
          : false,
  });
  const job = query.data?.job;
  const plan = query.data?.proposal;
  const control = useMutation({
    mutationFn: (op: Command) =>
      api<S["Campaign"]>(url + "/" + op, {
        method: "POST",
        headers: {
          "If-Match": '"' + (job?.sequence ?? 0) + '"',
          "X-Plan-SHA256":
            op === "guide"
              ? query.data!.guided_sha256!
              : query.data!.plan_sha256!,
        },
      }),
    onSettled: async () => {
      await query.refetch();
    },
  });
  if (query.error)
    return <ErrorBox error={query.error} retry={query.refetch} />;
  if (query.isPending) return <small>正在核对仿真计划…</small>;
  if (!plan)
    return (
      <small>双轮对照需要启用导航实验台，且现场阈值须匹配已验证的模板。</small>
    );
  const active = job?.state === "running" || job?.state === "queued";
  const locked = offline || control.isPending;
  const finding = job?.finding;
  const guided = job?.plan.advisor ? job.plan : query.data.guided;
  const chosen = job?.decisions[1]?.selection?.choice;
  const controlMs =
    chosen === "compare_alternate"
      ? alternate(plan.thresholds_ms[1])
      : plan.thresholds_ms[1];
  const unresolved =
    !!job?.plan.advisor &&
    !["compare_default", "compare_alternate"].includes(chosen ?? "");
  const thresholds = [plan.thresholds_ms[0], controlMs];
  const delta = controlMs - plan.thresholds_ms[0];
  return (
    <section className="nl" aria-label="双轮导航对照">
      <div className="line">
        <h3>
          <FlaskConical size={16} /> 超时阈值对照
        </h3>
        <span aria-live="polite" className="xp-flag">
          {job ? labels[job.state] : "待批准"}
        </span>
      </div>
      <p>
        保持场景和注入时长一致，仅调整监测器阈值。
        {unresolved ? (
          "B 轮阈值待决策"
        ) : (
          <>
            预计两次停车响应各变化 <b>{signed(delta)}</b>
          </>
        )}
        ，允许偏差 <span style={{ whiteSpace: "nowrap" }}>±160 ms</span>。
      </p>
      <div className="nl-rounds">
        {thresholds.map((ms, i) => {
          const receipt = job?.rounds[i]?.receipt;
          const current = job?.rounds.length === i && job.state === "running";
          return (
            <article key={ms} data-current={current}>
              <div className="line">
                <b>{i === 0 ? "A · 工单阈值" : "B · 对照阈值"}</b>
                <small>
                  {receipt
                    ? receipt.status === "passed"
                      ? "通过"
                      : "未通过"
                    : current
                      ? "运行中"
                      : job &&
                          ["needs_evidence", "failed", "cancelled"].includes(
                            job.state,
                          )
                        ? "未执行"
                        : "待运行"}
                </small>
              </div>
              <strong>
                {unresolved && i === 1 ? "—" : ms} <small>ms</small>
              </strong>
              {(["freeze", "blackout"] as const).map((phase) => {
                const value = receipt?.segments.find(
                  (x) => x.phase === phase,
                )?.reaction_ms;
                return (
                  <div key={phase} className="nl-metric">
                    <span>{phase === "freeze" ? "冻结" : "断流"}</span>
                    <div>
                      <i
                        style={{
                          width:
                            value == null ? 0 : Math.min(value / 11, 100) + "%",
                        }}
                      />
                    </div>
                    <b>{value == null ? "—" : value + " ms"}</b>
                  </div>
                );
              })}
              <div className="line">
                <small>
                  尝试 {job?.attempts[i] ?? 0} / {plan.max_attempts_per_round}
                </small>
                {receipt && (
                  <a
                    className="row"
                    href={"/api/v1/" + url + "/rounds/" + (i + 1)}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    证据报告 <ExternalLink size={13} />
                  </a>
                )}
              </div>
            </article>
          );
        })}
      </div>
      {guided && (
        <NavigationAdvisor
          key={query.data.guided_sha256 ?? job?.plan_sha256}
          plan={guided}
          job={job ?? null}
          locked={locked}
          approve={() => control.mutate("guide")}
        />
      )}
      {finding && (
        <div className="nl-result" data-status={finding.assessment}>
          <b>
            {
              {
                consistent: "仿真支持时效假设",
                conflict: "仿真与预期冲突",
                inconclusive: "证据不足",
              }[finding.assessment]
            }
          </b>
          {finding.freeze_delta_ms != null &&
            finding.blackout_delta_ms != null && (
              <span>
                冻结 {signed(finding.freeze_delta_ms)}　断流{" "}
                {signed(finding.blackout_delta_ms)}
              </span>
            )}
          <p>
            {job?.plan.advisor
              ? "判定来自独立验收规则。"
              : reasons[finding.reason]}{" "}
            实车根因仍待确认。
          </p>
        </div>
      )}
      {job?.state === "failed" &&
        job.attempts.some((n) => n === 2) &&
        !job?.decisions.at(-1)?.issue && (
          <p>本轮尝试次数已用完。请检查执行日志，再新建时效实验。</p>
        )}
      {job?.issue && <p role="status">{message(job.issue)}</p>}
      <div className="row">
        {!job && (
          <button
            className="primary"
            disabled={locked}
            onClick={() => control.mutate("approve")}
          >
            批准并执行两轮 <ArrowRight size={15} />
          </button>
        )}
        {active && (
          <button disabled={locked} onClick={() => control.mutate("pause")}>
            <Pause size={14} />
            暂停
          </button>
        )}
        {job?.state === "paused" && (
          <button disabled={locked} onClick={() => control.mutate("resume")}>
            <Play size={14} />
            恢复未完成轮次
          </button>
        )}
        {(active || job?.state === "paused" || job?.state === "planning") && (
          <button
            disabled={locked}
            onClick={() => {
              if (window.confirm("取消后本次对照不可恢复。确认取消？"))
                control.mutate("cancel");
            }}
          >
            <Square size={14} />
            取消
          </button>
        )}
        {!finding && (
          <small>
            隔离仿真 · 每次上限 {plan.wall_seconds_per_attempt} 秒 ·
            中途暂停会消耗一次尝试
          </small>
        )}
      </div>
      {control.error && (
        <ErrorBox error={control.error} retry={query.refetch} />
      )}
    </section>
  );
}

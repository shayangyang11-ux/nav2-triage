import { useRef, useState } from "react";
import { useQuery, useMutation } from "@tanstack/react-query";
import {
  Check,
  ChevronRight,
  ExternalLink,
  FlaskConical,
  History,
  Play,
  Plus,
  RefreshCcw,
  ShieldCheck,
  Timer,
  X,
} from "lucide-react";
import { api, command, client, message, type S } from "../shared/api";
import { date, short } from "../shared/labels";
import { CopyButton, Empty, ErrorBox, go, Loading } from "../shared/ui";
import NavigationLab from "./NavigationLab";
import HypothesisReview from "./HypothesisReview";
import TimingComparison from "./TimingComparison";
import TimingPatterns from "./TimingPatterns";
import "../experiments.css";

type Job = S["Experiment"];
type Tick = S["Approval"]["tick_ms"];
type Action = "run" | "cancel" | "recover" | "resume";
type Props = {
  id: string;
  run: string;
  selected: string | null;
  version: number;
  current: boolean;
  ready: boolean;
  offline: boolean;
};
const states: Record<Job["status"], string> = {
  queued: "已批准 · 待启动",
  running: "运行中",
  cancelling: "取消中",
  cancelled: "已取消",
  interrupted: "已中断",
  completed: "已完成",
  failed: "未通过",
  timed_out: "执行超时",
};
const live = (job?: Job) =>
  job?.status === "running" || job?.status === "cancelling";
const ms = (ns: string) => Number(ns) / 1e6;
const tools: Record<string, string> = {
  preview_scan_freshness: "扫描时效建议",
  inspect_execution_limits: "执行限额",
  inspect_timing_result: "时效结果",
  inspect_repeat_control: "重复时间戳对照",
  inspect_timing_patterns: "超时现象分解",
  inspect_hypothesis_review: "假设复核",
};
function Flag({ job }: { job: Job }) {
  return (
    <span className={"xp-flag xp-" + job.status}>{states[job.status]}</span>
  );
}

function Guard({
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

function Metrics({ items }: { items: [string, string][] }) {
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

function Draft({
  path,
  version,
  offline,
  open,
}: {
  path: string;
  version: number;
  offline: boolean;
  open: (id: string) => void;
}) {
  const [tick, setTick] = useState<Tick>(10);
  const token = useRef({ digest: "", key: "" });
  const preview = useQuery({
    queryKey: ["experiment-preview", path, version, tick],
    queryFn: () =>
      api<S["Proposal"]>(
        path + "/preview?version=" + version + "&tick_ms=" + tick,
      ),
    staleTime: 0,
  });
  const proposal = preview.data,
    plan = proposal?.plan;
  const approve = useMutation({
    mutationFn: (digest: string) => {
      if (token.current.digest !== digest)
        token.current = { digest, key: crypto.randomUUID() };
      return command<Job>(path, token.current.key, version, {
        tick_ms: tick,
        plan_sha256: digest,
      } satisfies S["Approval"]);
    },
    onSuccess: (job) => {
      void client.invalidateQueries({ queryKey: ["experiment-history", path] });
      open(job.experiment_id);
    },
    onError: () => {
      void preview.refetch();
      void client.invalidateQueries({ queryKey: ["detail"] });
    },
  });
  return (
    <section className="card xp-body">
      <div className="line">
        <h2>
          <FlaskConical />
          扫描消息时效检查
        </h2>
        <span className="xp-flag">待核对</span>
      </div>
      <p className="xp-intro">
        消息时间戳过旧时，录制端还在收到扫描吗？用这次调查的扫描记录和超时设置，逐点比较消息年龄与到达间隔。
      </p>
      <div className="row xp-ticks">
        <b>检查步长</b>
        <div className="row">
          {([10, 20, 50] as const).map((t) => (
            <button
              key={t}
              aria-pressed={tick === t}
              disabled={approve.isPending}
              onClick={() => {
                setTick(t);
                approve.reset();
              }}
            >
              {t} ms
            </button>
          ))}
        </div>
        <small>步长越短，检查点越密</small>
      </div>
      {preview.error ? (
        <ErrorBox error={preview.error} retry={preview.refetch} />
      ) : !plan || !proposal ? (
        <Loading />
      ) : (
        <>
          <Metrics
            items={[
              ["扫描记录", plan.scan_count + " 条"],
              [
                "检查点",
                proposal.review.results.preview_scan_freshness.facts.find(
                  (f) => f.name === "ticks",
                )?.value || "—",
              ],
              ["超时阈值", ms(plan.timeout_ns) + " ms"],
              [
                "事件窗口",
                (
                  Number(
                    BigInt(plan.window.end_ns) - BigInt(plan.window.start_ns),
                  ) / 1e9
                ).toFixed(3) + " s",
              ],
            ]}
          />
          <p className="xp-note">
            {plan.anchor
              ? "本计划将按原调查的监控事件时刻复核重复时间戳假设，保留事件和扫描的证据引用。"
              : "原调查缺少适用的监控事件。仍可复核窗口时序，事件假设将标记为证据不足。"}
          </p>
          <Guard
            plan={plan}
            digest={proposal.review.plan_sha256}
            review={proposal.review}
          />
          <div className="xp-foot line">
            <span>批准后冻结输入与环境。启动前仍可取消。</span>
            <button
              className="primary"
              disabled={offline || approve.isPending || preview.isFetching}
              onClick={() => approve.mutate(proposal.review.plan_sha256)}
            >
              <Check size={16} />
              {approve.isPending ? "正在入队…" : "批准并入队"}
            </button>
          </div>
        </>
      )}
      {approve.error && <ErrorBox error={approve.error} />}
    </section>
  );
}

function Outcome({
  offline,
  job,
  path,
  comparison,
  patterns,
  feedback,
  navigation,
}: {
  job: Job;
  path: string;
  comparison: S["ExperimentPanel"]["comparison"];
  patterns: S["ExperimentPanel"]["patterns"];
  feedback: S["ExperimentPanel"]["feedback"];
  navigation: S["ExperimentPanel"]["navigation"];
  offline: boolean;
}) {
  const result = job.result!;
  const first = result.first_stale_ns;
  const start = job.plan.window.start_ns;
  const [bad, fail] = useState(false);
  const [attempt, bump] = useState(0);
  return (
    <>
      <Metrics
        items={[
          ["超时检查点", result.stale_ticks + " / " + result.ticks],
          [
            "首次超时 · 窗口内",
            first
              ? "+" + Number(BigInt(first) - BigInt(start)) / 1e6 + " ms"
              : "未超时",
          ],
          ["最大消息年龄", ms(result.max_age_ns) + " ms"],
          ["超时阈值", ms(job.plan.timeout_ns) + " ms"],
        ]}
      />
      <div className="xp-finding">
        <b>{result.stale_ticks ? "超时分布" : "窗口内未观测到超时"}</b>
        {result.stale_ticks > 0 && (
          <span>
            时间戳过旧但近期有消息到达{" "}
            <strong>{result.recent_arrival_stale_ticks}</strong>{" "}
            次，距上次到达也超时 <strong>{result.arrival_gap_ticks}</strong>{" "}
            次。
          </span>
        )}
      </div>
      {feedback && (
        <HypothesisReview value={feedback} id={job.plan.request.case_id} />
      )}
      {navigation && (
        <>
          <NavigationLab key={path} path={path} offline={offline} />
          <details className="xp-feedback">
            <summary>导出单轮计划 · 独立运行</summary>
            <div className="line">
              <h3>单轮走廊导航</h3>
              <small>差速底盘 · 2 m 走廊导航 · 等待人工执行</small>
            </div>
            <p>
              冻结时间戳 {navigation.freeze_ms} ms，恢复后再断流{" "}
              {navigation.blackout_ms} ms。核对两次保护停车、恢复和到达目标。
            </p>
            <div className="row">
              <button
                onClick={() => {
                  const url = URL.createObjectURL(
                    new Blob([JSON.stringify(navigation, null, 2)], {
                      type: "application/json",
                    }),
                  );
                  const link = document.createElement("a");
                  link.href = url;
                  link.download = "navigation-plan.json";
                  link.click();
                  setTimeout(() => URL.revokeObjectURL(url), 1000);
                }}
              >
                下载实验计划
              </button>
              <small>
                将文件拖到 start-navigation.cmd 运行。仅导出计划，不连接设备。
              </small>
            </div>
          </details>
        </>
      )}
      <div className="xp-legend row">
        <span>消息年龄</span>
        <span>距上次到达</span>
        <span>超时阈值</span>
      </div>
      {bad ? (
        <ErrorBox
          error="无法加载时效曲线。"
          retry={() => {
            fail(false);
            bump((a) => a + 1);
          }}
        />
      ) : (
        <div className="xp-plot">
          <img
            src={"/api/v1/" + path + "/plot?v=" + attempt}
            onError={() => fail(true)}
            alt="扫描消息年龄与录制到达间隔曲线"
          />
        </div>
      )}
      {patterns && <TimingPatterns value={patterns} />}
      {comparison && <TimingComparison value={comparison} />}
      <div className="line xp-report">
        <small>
          按录制时钟计算。结果仅核对时间假设，无法单独证明实车故障。
        </small>
        <a
          className="row"
          target="_blank"
          rel="noopener noreferrer"
          href={"/api/v1/" + path + "/report"}
        >
          打开完整报告 <ExternalLink size={14} />
        </a>
      </div>
    </>
  );
}

function Receipt({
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
  const canStart =
    job.status === "queued" ||
    (job.status === "interrupted" && job.attempts < 2);
  const canCancel = ["queued", "interrupted", "running"].includes(job.status);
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
        {job.plan.request.tick_ms} ms · 已执行 {job.attempts} / 2 次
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
                : job.status === "queued"
                  ? "计划已冻结，等待操作员启动。"
                  : live(job)
                    ? "正在同步执行状态，离开页面不会取消实验。"
                    : "本次实验已结束，没有发布结果。"}
            </span>
            <div className="row">
              {live(job) && !start.isPending && (
                <button
                  disabled={blocked}
                  title="检查原执行进程是否仍在运行，不会重新派发"
                  onClick={() => change.mutate({ op: "recover", job })}
                >
                  <RefreshCcw size={14} />
                  核对中断
                </button>
              )}
              {canCancel && (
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
              {canStart && (
                <button
                  className="primary"
                  disabled={blocked || start.isPending}
                  onClick={() => {
                    change.reset();
                    start.mutate({
                      op: job.status === "queued" ? "run" : "resume",
                      job,
                    });
                  }}
                >
                  <Play size={15} />
                  {start.isPending
                    ? "正在启动…"
                    : job.status === "queued"
                      ? "启动实验"
                      : "恢复实验"}
                </button>
              )}
            </div>
          </div>
          {job.status === "interrupted" && (
            <p>
              {job.attempts >= 2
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

export default function Experiments(props: Props) {
  if (!props.ready)
    return (
      <section className="card">
        <Empty>
          <FlaskConical size={28} />
          <h2>等待已完成的调查</h2>
          <p>调查完成后，可用已核验的扫描记录创建实验。</p>
        </Empty>
      </section>
    );
  return <Desk {...props} />;
}
function Desk({ id, run, version, selected, current, offline }: Props) {
  const path = "cases/" + id + "/runs/" + run + "/experiments";
  const history = useQuery({
    queryKey: ["experiment-history", path],
    queryFn: () => api<S["ExperimentHistory"]>(path),
    staleTime: 0,
    refetchInterval: (q) => (q.state.data?.experiments.some(live) ? 650 : 6000),
  });
  const jobs = history.data?.experiments || [];
  const open = (experiment: string) =>
    go(id, { view: "experiments", run, experiment });
  const pick =
    selected && /^[a-f0-9]{32}$/.test(selected)
      ? selected
      : selected === "new"
        ? ""
        : jobs[0]?.experiment_id || "";
  if (!history.data)
    return history.error ? (
      <ErrorBox error={history.error} retry={history.refetch} />
    ) : (
      <Loading />
    );
  return (
    <div className="xp">
      <aside className="card">
        <div className="line">
          <h2>
            <History />
            实验记录
          </h2>
          <button disabled={!current || !pick} onClick={() => open("new")}>
            <Plus size={15} />
            新建实验
          </button>
        </div>
        <small>调查 {short(run)} · 最近 20 次及全部未结束任务</small>
        {history.error && (
          <ErrorBox error={history.error} retry={history.refetch} />
        )}
        <div className="xp-list">
          {!pick && current && (
            <div className="xp-draft">
              <FlaskConical size={16} />
              扫描时效建议 <ChevronRight size={16} />
            </div>
          )}
          {jobs.map((j) => (
            <button
              key={j.experiment_id}
              aria-pressed={pick === j.experiment_id}
              onClick={() => open(j.experiment_id)}
            >
              <span className="line">
                <code>{short(j.experiment_id)}</code>
                <Flag job={j} />
              </span>
              <small>
                {date(j.events[0].utc)} · {j.plan.request.tick_ms} ms
              </small>
            </button>
          ))}
        </div>
      </aside>
      {pick ? (
        <Receipt
          key={pick}
          identity={pick}
          path={path}
          offline={offline || !!history.error}
          version={version}
        />
      ) : current ? (
        <Draft
          key={version}
          version={version}
          path={path}
          offline={offline || !!history.error}
          open={open}
        />
      ) : (
        <section className="card">
          <Empty>
            当前调查仅可回查历史记录。请在最新资料的调查完成后创建实验。
          </Empty>
        </section>
      )}
    </div>
  );
}

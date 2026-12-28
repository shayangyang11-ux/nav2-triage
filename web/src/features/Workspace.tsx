import { useEffect, useRef, useState, lazy, Suspense } from "react";
import { useQuery, useMutation } from "@tanstack/react-query";
import {
  Play,
  ClipboardCheck,
  GitCompareArrows,
  RotateCw,
  Square,
  Layers,
  Workflow,
  ChartSpline,
  FlaskConical,
  GitPullRequest,
  CheckCircle2,
  AlertTriangle,
  Clock3,
  Box,
  FileText,
  Radio,
  ArrowRight,
} from "lucide-react";
import {
  api,
  active,
  command,
  type S,
  refresh,
  client,
  message,
} from "../shared/api";
import {
  date,
  short,
  words,
  tools,
  size,
  titles,
  stateNames,
} from "../shared/labels";
import {
  Status,
  KV,
  ErrorBox,
  Empty,
  Loading,
  CopyButton,
  go,
} from "../shared/ui";
import { ReviewPanel } from "./Review";
import { Compare } from "./Compare";
import { Receipt } from "./Handoff";
import { CaptureCard } from "./CaptureCard";
const Evidence = lazy(() => import("./Evidence"));
const Experiments = lazy(() => import("./Experiments"));
const Engineering = lazy(() => import("./Engineering"));

function useRun(run: string, watch: boolean) {
  const snapshot = useQuery({
    queryKey: ["snapshot", run],
    queryFn: () => api<S["Snapshot"]>("runs/" + run),
    enabled: !!run,
    refetchInterval: (q) =>
      q.state.data?.status === "open" && watch ? 1800 : false,
  });
  const [lost, setLost] = useState(false);
  const open = snapshot.data?.status === "open" && watch;
  useEffect(() => {
    if (!watch && snapshot.data?.status === "open") {
      void client.invalidateQueries({ queryKey: ["snapshot", run] });
    }
  }, [watch, run, snapshot.data?.status]);
  useEffect(() => {
    if (!open) return;
    const key = ["snapshot", run];
    let cursor = client.getQueryData<S["Snapshot"]>(key)?.seq || 0;
    const stream = new EventSource(
      "/api/v1/runs/" + run + "/events?after=" + cursor,
    );
    const sync = () => {
      stream.close();
      refresh();
    };
    stream.onopen = () => setLost(false);
    stream.onerror = () => {
      setLost(true);
      refresh();
    };
    stream.addEventListener("resync", sync);
    stream.addEventListener("interrupted", sync);
    stream.addEventListener("progress", (e) => {
      try {
        const data = JSON.parse(e.data);
        const event: S["Event"] = data.event;
        if (
          data.schema_version !== "progress/v1" ||
          data.run_id !== run ||
          event.schema_version !== "1" ||
          event.seq !== Number(e.lastEventId) ||
          typeof event.kind !== "string"
        )
          return sync();
        if (event.seq <= cursor) return;
        if (event.seq !== cursor + 1) return sync();
        cursor = event.seq;
        if (["completed", "cancelled", "failed"].includes(event.kind))
          return sync();
        client.setQueryData<S["Snapshot"]>(key, (old) =>
          old && old.seq === cursor - 1
            ? { ...old, seq: cursor, events: [...old.events, event] }
            : old,
        );
      } catch {
        sync();
      }
    });
    return () => stream.close();
  }, [run, open]);
  return { ...snapshot, lost: lost && open };
}

function Steps({ snap }: { snap: S["Snapshot"] }) {
  const groups = new Map<number, S["Event"][]>();
  for (const e of snap.events)
    groups.set(e.step, [...(groups.get(e.step) || []), e]);
  return (
    <section className="card">
      <div className="line pad">
        <h2>已提交的调查步骤</h2>
        <span className="muted">
          {snap.seq} 条事件 · 已用 {snap.metrics.executions} /{" "}
          {snap.limits.tools} 次工具执行
        </span>
      </div>
      {[...groups].map(([step, events]) => {
        const tool = events.find((e) => e.tool)?.tool;
        const end = events.at(-1)!;
        return (
          <details className="step" key={step}>
            <summary>
              <code>{String(step).padStart(2, "0")}</code>
              <b>
                {tool
                  ? tools[tool] || tool
                  : step
                    ? "提交与校验"
                    : "初始化调查"}
              </b>
              <small>{end.elapsed_ms} ms</small>
            </summary>
            {events.map((e) => (
              <div className="event" key={e.seq}>
                <code>
                  #{e.seq}　{e.kind}
                </code>
                <span>
                  {e.tool || e.code || "—"}{" "}
                  {e.attempt ? "· 第 " + e.attempt + " 次" : ""}
                </span>
                <small>{e.elapsed_ms} ms</small>
              </div>
            ))}
          </details>
        );
      })}
    </section>
  );
}

export function Workspace({
  id,
  params,
}: {
  id: string;
  params: URLSearchParams;
}) {
  const query = useQuery({
    queryKey: ["detail", id],
    queryFn: () => api<S["Detail"]>("cases/" + id),
    refetchInterval: (q) => (active(q.state.data?.latest_job) ? 300 : 8000),
  });
  const d = query.data;
  const job =
    d?.latest_job?.revision_id === d?.current_revision_id
      ? d?.latest_job
      : null;
  const running = active(job),
    paused = job?.status === "interrupted";
  const requested = params.get("run");
  const newest = d?.case.revisions.at(-1);
  const run =
    requested ||
    (running || paused
      ? job?.run_id
      : d?.selected_run_id || newest?.runs.at(-1)?.run_id) ||
    "";
  const rev = run
    ? d?.case.revisions.find((r) => r.runs.some((l) => l.run_id === run))
    : newest;
  const snapshot = useRun(rev ? run : "", !!running);
  const ack = useRef({ op: "", key: "" });
  const action = useMutation({
    mutationFn: (op: string) => {
      const path =
        op === "cancel"
          ? "jobs/" + job?.job_id + "/cancel"
          : op === "resume"
            ? "runs/" + job?.run_id + "/resume"
            : "revisions/" + d?.current_revision_id + "/runs";
      const token = path + "@" + d!.case.version;
      if (ack.current.op !== token)
        ack.current = { op: token, key: crypto.randomUUID() };
      return command<S["Job"]>(
        path,
        ack.current.key,
        op === "cancel" ? undefined : d!.case.version,
      );
    },
    onSuccess: (j) => {
      ack.current.op = "";
      client.setQueryData<S["Detail"]>(["detail", id], (old) =>
        old ? { ...old, latest_job: j } : old,
      );
      go(id, {}, true);
      refresh();
    },
    onError: () => refresh(),
  });
  if (query.error && !d)
    return <ErrorBox error={query.error} retry={query.refetch} />;
  if (!d || !newest) return <Loading />;
  if (!rev)
    return <ErrorBox error="这次运行不属于当前工单。请从工单中心重新打开。" />;
  const m = rev.material;
  const snap = snapshot.data;
  const status =
    (!requested && (running || paused) ? job?.status : snap?.status) ||
    job?.status ||
    "idle";
  const view =
    params.get("view") ||
    ((running || paused) && !requested ? "steps" : "evidence");
  const decision = snap?.decision;
  const key = run + ":" + rev.revision_id;
  return (
    <>
      <div className="heading line">
        <div>
          <div className="row">
            <h1>{d.case.title}</h1>
            <Status state={d.workflow} />
            {(running ||
              paused ||
              status === "failed" ||
              status === "cancelled") && <Status state={status} />}
          </div>
          <div className="meta row">
            <span>
              <Box />
              {m.device_id || "未声明设备"}
            </span>
            <span>
              <FileText />
              {m.incident_id}
            </span>
            <span>
              <Clock3 />
              {date(rev.created_utc)}
            </span>
          </div>
        </div>
        <div className="row">
          {run && (
            <select
              aria-label="选择调查运行"
              value={run}
              onChange={(e) => go(id, { run: e.target.value })}
            >
              {d.case.revisions.flatMap((r) =>
                r.runs.map((link, i) => (
                  <option key={link.run_id} value={link.run_id}>
                    V{r.ordinal} · 调查 {i + 1}　{short(link.run_id)}
                  </option>
                )),
              )}
            </select>
          )}
          {running || paused ? (
            <>
              <button
                className="danger"
                disabled={action.isPending}
                onClick={() => {
                  if (confirm("取消将封存当前调查，无法继续恢复。确认取消？"))
                    action.mutate("cancel");
                }}
              >
                <Square size={14} />
                取消调查
              </button>
              {paused && (
                <button
                  className="primary"
                  disabled={action.isPending}
                  onClick={() => action.mutate("resume")}
                >
                  恢复调查
                </button>
              )}
            </>
          ) : rev === newest && d.workflow !== "closed" ? (
            <button
              className="primary"
              disabled={action.isPending}
              onClick={() => action.mutate("start")}
            >
              {run ? <RotateCw size={15} /> : <Play size={15} />}
              {run ? "重新调查" : "开始调查"}
            </button>
          ) : rev !== newest ? (
            <button onClick={() => go(id)}>返回最新版</button>
          ) : null}
        </div>
      </div>
      {query.error && (
        <ErrorBox
          error="服务连接暂时中断，当前显示上次读取的工单。请保留页面，连接恢复后再提交。"
          retry={query.refetch}
        />
      )}
      {action.error && <ErrorBox error={action.error} />}
      <CaptureCard capture={m.capture} />
      {job?.error_code && (
        <ErrorBox
          error={
            "最近任务 · " +
            message(job.error_code) +
            (job.status === "failed" && d.selected_run_id && !requested
              ? " 当前保留上次已完成的结果。"
              : "")
          }
        />
      )}
      {job?.status === "cancelled" && d.selected_run_id && !requested && (
        <p>最近任务已取消，保留上次完成的调查。</p>
      )}
      <nav className="tabs">
        {(
          [
            ["evidence", "证据时间轴", ChartSpline],
            ["steps", "调查步骤", Workflow],
            ["experiments", "实验验证", FlaskConical],
            ["engineering", "修复与回归", GitPullRequest],
            ["versions", "资料版本", Layers],
            ["compare", "版本对照", GitCompareArrows],
            ["review", "人工复核", ClipboardCheck],
          ] as const
        ).map(([k, label, Icon]) => (
          <button
            key={k}
            aria-pressed={view === k}
            onClick={() =>
              go(id, {
                ...Object.fromEntries(params),
                view: k,
                run: [
                  "experiments",
                  "engineering",
                  "review",
                  "compare",
                ].includes(k)
                  ? run
                  : requested || "",
                experiment:
                  k === "experiments" ? params.get("experiment") || "" : "",
              })
            }
          >
            <Icon size={17} />
            {label}
            {k === "versions" && <small>{d.case.revisions.length}</small>}
          </button>
        ))}
      </nav>
      {view === "engineering" ? (
        <Suspense fallback={<Loading />}>
          <Engineering
            key={key}
            id={id}
            run={run}
            version={d.case.version}
            ready={d.completed_runs.includes(run)}
            offline={!!query.error || !!running || paused}
          />
        </Suspense>
      ) : view === "experiments" ? (
        <Suspense fallback={<Loading />}>
          <Experiments
            key={key}
            id={id}
            run={run}
            selected={params.get("experiment")}
            version={d.case.version}
            ready={d.completed_runs.includes(run)}
            current={
              rev === newest &&
              newest.runs.at(-1)?.run_id === run &&
              !running &&
              !paused
            }
            offline={!!query.error}
          />
        </Suspense>
      ) : view === "review" ? (
        <ReviewPanel
          key={run}
          d={d}
          run={run}
          evidence={params.get("evidence") || ""}
          draft={params.get("draft") || ""}
          busy={!!running || paused}
          offline={!!query.error}
        />
      ) : view === "compare" ? (
        <Compare d={d} params={params} run={run} />
      ) : view === "versions" ? (
        <section className="card">
          {d.case.revisions.map((r) => (
            <article className="pad version" key={r.revision_id}>
              <h2>
                V{r.ordinal}　{r.material.incident_id}
              </h2>
              <KV name="资料说明">
                {r.reason === "Initial import" ? "首次导入" : r.reason}
              </KV>
              <Receipt c={d.case} r={r} />
              <KV name="资料大小">{size(r.material.size_bytes)}</KV>
              <KV name="输入 SHA-256">
                <code>{r.material.input_sha256}</code>
              </KV>
              {r.runs.map((link) => (
                <button
                  key={link.run_id}
                  onClick={() => go(id, { run: link.run_id })}
                >
                  调查 {short(link.run_id)} <ArrowRight size={15} />
                </button>
              ))}
            </article>
          ))}
        </section>
      ) : (
        <>
          {(running || paused) && (
            <div className="hint" role="status">
              <Radio size={16} />
              {stateNames[job!.status]} ·{" "}
              {snapshot.lost
                ? "正在重新连接，暂用快照更新"
                : paused
                  ? "请恢复调查或取消任务"
                  : (snap?.seq || 0) + " 条事件已提交"}
            </div>
          )}
          {snapshot.error ? (
            <ErrorBox error={snapshot.error} retry={snapshot.refetch} />
          ) : run && !snap ? (
            <Loading />
          ) : !snap ? (
            <section className="card">
              <Empty>
                <FileText size={32} />
                <h2>{running ? "正在准备资料" : "调查资料"}</h2>
                <p>
                  V{rev.ordinal}　{m.incident_id}　·　{size(m.size_bytes)}　·　
                  {m.warnings.length} 条预检提示
                </p>
                {!running && <span>点击右上方「开始调查」分析这份录制。</span>}
              </Empty>
            </section>
          ) : view === "steps" || !decision ? (
            <Steps snap={snap} />
          ) : (
            <>
              <div
                className={
                  "summary line" +
                  (decision.verdict === "inconclusive" ? " uncertain" : "")
                }
              >
                <div className="row">
                  {decision.verdict === "inconclusive" ? (
                    <AlertTriangle size={20} />
                  ) : (
                    <CheckCircle2 size={20} />
                  )}
                  <b>{words[decision.verdict] || decision.verdict}</b>
                  <strong>
                    {decision.boundary ? words[decision.boundary] : ""}
                  </strong>
                  <span>{titles[decision.reason] || decision.reason}</span>
                </div>
                <CopyButton text={run} label="复制运行编号">
                  运行 ID
                </CopyButton>
              </div>
              <Suspense fallback={<Loading />}>
                <Evidence
                  key={key}
                  id={id}
                  run={run}
                  params={params}
                  decision={decision}
                />
              </Suspense>
            </>
          )}
        </>
      )}
    </>
  );
}

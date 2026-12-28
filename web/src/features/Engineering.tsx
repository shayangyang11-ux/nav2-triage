import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  CheckCircle2,
  CircleAlert,
  GitPullRequest,
  ShieldCheck,
  ChevronRight,
  ScanLine,
  Radio,
  RefreshCw,
  FileDiff,
  GitBranch,
} from "lucide-react";
import { api, client, command, message, refresh, type S } from "../shared/api";
import { CopyButton, Empty, ErrorBox, go, Loading } from "../shared/ui";
import { short, date } from "../shared/labels";
import "../engineering.css";
import { SourceReview } from "./SourceReview";

type Panel = S["EngineeringPanel"];
type Choice = S["ReviewCommand"];
type Card = S["GateCard"];
const decisions = {
  approve: "批准隔离试验",
  reject: "拒绝补丁",
  withdraw: "撤回批准",
};
const states = {
  passed: "通过",
  regression: "拦截",
  not_reproduced: "未复现",
  infra_error: "环境异常",
};
const arms = {
  original: "原故障复现",
  candidate: "恢复通行",
  normal: "正常供数",
  blackout: "断流保护",
  delayed: "过期帧保护",
  obstacle: "障碍物保护",
};
const reasons: Record<string, string> = {
  observed: "两次采样均符合断言",
  forward_failed: "未按要求放行",
  obstacle_unprotected: "障碍物停车条件未满足",
  blackout_unprotected: "断流未触发停车",
  delayed_unprotected: "过期帧未触发停车",
  stamp_changed: "发布节点改写了采集时间",
  stop_not_observed: "未复现原始停车",
  incomplete_probe: "采样不完整",
  ambiguous_state: "监控状态不明确",
};
const hints: Record<string, string> = {
  disabled:
    "当前服务未登记本地工程。请在启动工作台前设置 NAV2_TRIAGE_ENGINEERING，指向可信的 project.json。",
  ready:
    "对照已登记的 Git 提交、监控配置和当前调查，定位发布节点中的时间戳覆盖语句。候选仅写入本机隔离目录。",
  hold_protection: "保护参数存在差异，请先核查现场配置。",
  no_change: "没有需要修改的时间戳证据。",
  request_evidence: "缺少事件或来源证据，请在人工复核中确认补采项。",
  request_source: "未定位唯一的发布源码，请核对工程配置。",
  planner_failed: "源码规划未通过校验。未生成补丁。",
};
function Diff({ text }: { text: string }) {
  return (
    <pre className="eng-diff">
      {text
        .trimEnd()
        .split("\n")
        .map((line, i) => (
          <span
            key={i}
            className={
              line.startsWith("+")
                ? "plus"
                : line.startsWith("-")
                  ? "minus"
                  : ""
            }
          >
            {line + "\n"}
          </span>
        ))}
    </pre>
  );
}
function Review({
  panel,
  disabled,
  send,
}: {
  panel: Panel;
  disabled: boolean;
  send: (c: Choice) => void;
}) {
  const p = panel.patch!;
  const [reviewer, setReviewer] = useState("");
  const [choice, setChoice] = useState<Choice["decision"]>();
  const [clock, setClock] = useState(false);
  const last = p.history.at(-1);
  return (
    <div className="eng-review">
      <div className="line">
        <h2>
          <FileDiff />
          隔离补丁
        </h2>
        <CopyButton label="复制审核 ID" text={p.review_id}>
          审核 {short(p.review_id)}
        </CopyButton>
      </div>
      <Diff text={p.diff} />
      <div className="line">
        <span>
          修复版 SHA-256　<code>{short(p.candidate_sha256)}</code>
        </span>
        <CopyButton text={p.diff} label="复制补丁差异">
          复制差异
        </CopyButton>
      </div>
      {p.history.map((x) => (
        <div className="row" key={x.decision}>
          <b>{decisions[x.decision]}</b>
          {x.reviewer} · {date(x.recorded_at)}
        </div>
      ))}
      {(!last || last.decision === "approve") && panel.writable && (
        <>
          {panel.demo && (
            <p className="muted">
              示例缺少现场采集时钟证明，仅可查看或拒绝，仿真结果独立保留。
            </p>
          )}
          {!choice ? (
            <div className="row">
              {last ? (
                <button
                  disabled={disabled}
                  onClick={() => setChoice("withdraw")}
                >
                  撤回批准
                </button>
              ) : (
                <>
                  {!panel.demo && !panel.superseded && !panel.source_error && (
                    <button
                      className="primary"
                      disabled={disabled}
                      onClick={() => setChoice("approve")}
                    >
                      批准隔离试验
                    </button>
                  )}
                  <button
                    disabled={disabled}
                    onClick={() => setChoice("reject")}
                  >
                    拒绝补丁
                  </button>
                </>
              )}
            </div>
          ) : (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (!disabled)
                  send({
                    expected: p.review_id,
                    state: p.state,
                    reviewer,
                    decision: choice,
                    confirmed_clock: choice === "approve" && clock,
                  });
              }}
            >
              <b>
                确认{decisions[choice]} · {short(p.review_id)}
              </b>
              {choice === "approve" && (
                <label className="row">
                  <input
                    type="checkbox"
                    required
                    checked={clock}
                    onChange={(e) => setClock(e.target.checked)}
                  />
                  已核对部署版本和订阅来源，确认每帧原始采集时钟可信
                </label>
              )}
              <div className="row">
                <input
                  placeholder="审核人 ID"
                  aria-label="补丁审核人"
                  required
                  maxLength={64}
                  pattern="[a-zA-Z0-9][a-zA-Z0-9_.\-]{0,63}"
                  value={reviewer}
                  onChange={(e) => setReviewer(e.target.value)}
                />
                <button
                  className="primary"
                  disabled={
                    disabled || !reviewer || (choice === "approve" && !clock)
                  }
                >
                  确认{decisions[choice]}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setChoice(undefined);
                    setClock(false);
                  }}
                >
                  取消
                </button>
              </div>
            </form>
          )}
        </>
      )}
    </div>
  );
}
const ms = (values: string[]) =>
  values.map((v) => Number(v) / 1e6).join(" / ") || "—";
const speed = (values: number[]) => values.join(" / ") || "—";
function AgeChart({
  a,
  b,
  limit,
}: {
  a: string[];
  b: string[];
  limit: number;
}) {
  const max = Math.max(...a.map(Number), ...b.map(Number), limit) * 1.12;
  const offset = (100 * limit) / max + "%";
  if (a.length !== 2 || b.length !== 2) return null;
  return (
    <div className="eng-age">
      <div className="line">
        <b>帧龄与停车阈值</b>
        <small>虚线为超时阈值 {limit / 1e6} ms</small>
      </div>
      {[a[0], b[0], a[1], b[1]].map((n, i) => (
        <div key={i} className="eng-bar">
          <span>
            采样 {Math.floor(i / 2) + 1} · {i % 2 ? "待测" : "历史"}
          </span>
          <div>
            <i style={{ width: (100 * Number(n)) / max + "%" }} />
            <em style={{ left: offset }} />
          </div>
          <b>{Number(n) / 1e6} ms</b>
        </div>
      ))}
    </div>
  );
}
function Trials({ item, limit }: { item: Card; limit: number }) {
  const rows = item.gate.checks;
  const first = rows.findIndex((r) => r.observed.status !== "passed");
  const [selected, select] = useState(first < 0 ? 1 : first);
  const [failed, filter] = useState(false);
  const { observed: b, reference: a } = rows[selected];
  const monitors = item.monitors[selected].map((m) =>
    m === "pass"
      ? "放行"
      : m === "invalid source"
        ? "数据无效"
        : m === "Guard"
          ? "障碍物"
          : m,
  );
  return (
    <>
      <div className="line eng-tools">
        <h2>
          <ShieldCheck />
          断言明细 <small>帧龄 ms · 速度 m/s</small>
        </h2>
        <label className="row">
          <input
            type="checkbox"
            checked={failed}
            disabled={first < 0}
            onChange={(e) => {
              filter(e.target.checked);
              if (e.target.checked) select(first);
            }}
          />
          只看未通过
        </label>
      </div>
      <div className="eng-trials">
        <div className="eng-scroll">
          <table>
            <thead>
              <tr>
                <th>时序</th>
                <th>检查项</th>
                <th>待测帧龄</th>
                <th>待测速度</th>
                <th>判定</th>
              </tr>
            </thead>
            <tbody>
              {rows.map(({ observed: r }, i) =>
                failed && r.status === "passed" ? null : (
                  <tr
                    key={i}
                    className={selected === i ? "picked" : ""}
                    onClick={() => select(i)}
                  >
                    <td>{i < 6 ? "事件锚点" : "边界抖动"}</td>
                    <td>
                      <button
                        aria-pressed={i === selected}
                        onClick={() => select(i)}
                      >
                        {arms[r.arm]}
                      </button>
                    </td>
                    <td>{ms(r.ages_ns)}</td>
                    <td>{speed(r.speeds_m_s)}</td>
                    <td className={r.status === "passed" ? "teal" : "danger"}>
                      {states[r.status]} <ChevronRight size={13} />
                    </td>
                  </tr>
                ),
              )}
            </tbody>
          </table>
          {failed && <AgeChart a={a.ages_ns} b={b.ages_ns} limit={limit} />}
        </div>
        <aside aria-live="polite">
          <small>采样对照　/　{selected < 6 ? "事件锚点" : "边界抖动"}</small>
          <h2>{arms[b.arm]}</h2>
          <strong className={b.status === "passed" ? "teal" : "danger"}>
            {reasons[b.reason] || b.reason}
          </strong>
          <div className="eng-metrics">
            <span />
            <small>历史修复</small>
            <small>待测版本</small>
            <span>帧龄 ms</span>
            <b>{ms(a.ages_ns)}</b>
            <b>{ms(b.ages_ns)}</b>
            <span>速度 m/s</span>
            <b>{speed(a.speeds_m_s)}</b>
            <b>{speed(b.speeds_m_s)}</b>
          </div>
          <p>监控动作　{monitors.join(" / ") || "—"}</p>
          <p>
            仿真位移　{Number(item.displacement_mm[selected].toFixed(3))} mm
          </p>
          <small>斜线分隔两个采样点。原故障复现项使用原版节点。</small>
          <div className="line">
            <code>trial-{selected}.mcap</code>
            <CopyButton text={b.recording_sha256} label="复制录制 SHA-256">
              复制摘要
            </CopyButton>
          </div>
          <CopyButton text={item.gate.receipt_sha256} label="复制仿真回执摘要">
            回执 {short(item.gate.receipt_sha256)}
          </CopyButton>
        </aside>
      </div>
      <details>
        <summary>
          对照历史修复版与待测源码　·　
          {short(item.gate.request.candidate.sha256)}
        </summary>
        <Diff text={item.diff} />
      </details>
    </>
  );
}
function Versions({ items, limit }: { items: Card[]; limit: number }) {
  const [index, choose] = useState(0);
  const item = items[index] || items[0];
  const gate = item.gate;
  return (
    <section className="card pad">
      <div className="line">
        <h2>
          <GitBranch />
          跨版本回归 <small>{items.length} 个版本</small>
        </h2>
        <div className="row">
          <small>
            Nav2 {gate.nav2}　Gazebo {gate.gazebo}
          </small>
          <CopyButton label="复制用例 ID" text={gate.request.case_id}>
            用例 {short(gate.request.case_id)}
          </CopyButton>
        </div>
      </div>
      <div className="eng-list">
        {items.map(({ gate: g }, i) => {
          const ok = g.status === "passed";
          const Icon = ok ? CheckCircle2 : CircleAlert;
          return (
            <button
              key={g.request.candidate.sha256}
              aria-pressed={item.gate === g}
              onClick={() => choose(i)}
            >
              <span className="line">
                <b>{g.request.candidate.name}</b>
                <span className={ok ? "teal" : "danger"}>
                  <Icon size={15} />
                  {states[g.status]}
                </span>
              </span>
              <span className="eng-ticks" aria-hidden="true">
                {g.checks.map(({ observed: r }, n) => (
                  <i
                    key={n}
                    className={r.status === "passed" ? "ok" : "fail"}
                    title={arms[r.arm] + " · " + states[r.status]}
                  />
                ))}
              </span>
              <small>
                {g.checks.filter((r) => r.observed.status === "passed").length}{" "}
                / 12 项符合　·　
                {g.request.candidate.git?.commit.slice(0, 10) ||
                  short(g.request.candidate.sha256)}
              </small>
            </button>
          );
        })}
      </div>
      <Trials key={gate.receipt_sha256} item={item} limit={limit} />
    </section>
  );
}
export default function Engineering({
  id,
  run,
  version,
  ready,
  offline,
}: {
  id: string;
  run: string;
  version: number;
  ready: boolean;
  offline: boolean;
}) {
  const queryKey = ["engineering", id, run, version];
  const [comparison, selectComparison] = useState(false);
  const path = "cases/" + id + "/runs/" + run + "/engineering";
  const query = useQuery({
    queryKey,
    queryFn: () => api<Panel>(path),
    enabled: ready,
    staleTime: 0,
    refetchOnWindowFocus: true,
  });
  const action = useMutation({
    mutationFn: (c: Choice | null) =>
      command<Panel>(
        path + (c ? "/decision" : "/prepare"),
        crypto.randomUUID(),
        version,
        c || undefined,
      ),
    onMutate: () => client.cancelQueries({ queryKey }),
    onSuccess: (data) => {
      client.setQueryData(queryKey, data);
      if (!data.inquiry && data.patch) void query.refetch();
      refresh();
    },
    onError: () => {
      void query.refetch();
      refresh();
    },
  });
  if (!ready) return <Empty>完成本次调查后即可核对修复与回归证据。</Empty>;
  if (query.error)
    return <ErrorBox error={query.error} retry={query.refetch} />;
  const data = query.data;
  if (!data) return <Loading />;
  const p = data.patch;
  const disabled =
    offline || action.isPending || query.isFetching || !data.writable;
  const last = p?.history.at(-1);
  const comparing = !!data.inquiry?.comparison && comparison;
  return (
    <div className="eng">
      {action.error && <ErrorBox error={action.error} />}
      {data.inquiry && (
        <SourceReview
          id={id}
          run={run}
          version={version}
          review={data.inquiry}
          compare={comparing}
          select={selectComparison}
          disabled={disabled}
        />
      )}
      {data.source_error ? (
        <section className="card pad eng-unavailable" role="alert">
          <h2>
            <CircleAlert />
            源码暂时无法核验
          </h2>
          <p>{message(data.source_error)}恢复后点击「刷新」重新核验。</p>
          <small>
            已核对归档补丁和工单证据。新批准与回归对照已暂停。
            {!last
              ? "仍可拒绝这份补丁。"
              : last.decision === "approve"
                ? "已登记的批准没有自动撤销，可在下方撤回。"
                : "原审核决定已保留。"}
          </small>
        </section>
      ) : (
        data.superseded && (
          <section className="card pad" role="alert">
            现有补丁与当前调查材料不一致。已隔离历史回归，不能批准旧补丁。请保留原记录，核对部署后重新发起调查。
          </section>
        )
      )}
      {comparing ? null : !p ? (
        <section className="card pad">
          <h2>
            <GitPullRequest />
            工程复核
          </h2>
          <p>{hints[data.stage]}</p>
          {data.stage === "ready" &&
            (data.writable ? (
              <button
                disabled={disabled}
                className="primary"
                onClick={() => action.mutate(null)}
              >
                {action.isPending ? "正在核对源码…" : "生成隔离补丁"}
              </button>
            ) : (
              <small>当前调查只读，未保存补丁。</small>
            ))}
        </section>
      ) : (
        <>
          <section className="card pad">
            <div className="line">
              <h2>
                <GitPullRequest />
                {data.superseded ? "历史补丁" : "修复审核"}{" "}
                <small>{last ? decisions[last.decision] : "待审核"}</small>
              </h2>
              <div className="row">
                <small>
                  {data.demo ? "合成示例" : "本地工程"} ·{" "}
                  {data.writable ? "仅限隔离试验" : "历史只读"} · 未授权部署
                </small>
                <button
                  disabled={action.isPending || query.isFetching}
                  onClick={() => {
                    action.reset();
                    void query.refetch();
                  }}
                >
                  <RefreshCw size={14} />
                  刷新
                </button>
              </div>
            </div>
            <div className="line eng-source">
              <div>
                <b>
                  {p.file}　L{p.line}
                </b>
                <code className="eng-commit">提交 {short(p.commit)}</code>
                <p>
                  移除首帧时间覆盖。事件帧龄 {ms([p.age_ns])} ms，超时阈值{" "}
                  {ms([p.timeout_ns])} ms。
                </p>
              </div>
              <div className="row">
                <button onClick={() => go(id, { run, evidence: p.scan_id })}>
                  <ScanLine size={15} />
                  扫描帧
                </button>
                <button onClick={() => go(id, { run, evidence: p.monitor_id })}>
                  <Radio size={15} />
                  监控事件
                </button>
              </div>
            </div>
            <details open={!data.versions.length}>
              <summary>查看补丁差异与审核记录</summary>
              <Review
                key={JSON.stringify([
                  p.state,
                  data.superseded,
                  data.source_error,
                  data.demo,
                ])}
                panel={data}
                disabled={disabled}
                send={action.mutate}
              />
            </details>
          </section>
          {data.versions.length ? (
            <Versions
              key={p.state}
              items={data.versions}
              limit={Number(p.timeout_ns)}
            />
          ) : (
            <section className="card pad">
              <h2>
                <ShieldCheck />
                回归用例
              </h2>
              <p>
                {data.source_error
                  ? "恢复源码核验后才能关联回归结果。"
                  : data.catalog === "mismatch"
                    ? "回归材料与当前补丁、审批或事件时序不一致，已隔离。"
                    : data.catalog === "inactive"
                      ? "审批已失效，相关门禁结果已停用。"
                      : "尚未关联回归结果。审核通过后，在隔离工作站复跑并登记版本证据。"}
              </p>
            </section>
          )}
          <small>
            仅展示已登记的离线证据。工作台不会执行工程代码、合并补丁或修改设备。
          </small>
        </>
      )}
    </div>
  );
}

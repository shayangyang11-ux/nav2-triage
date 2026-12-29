import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  ChevronLeft,
  ChevronRight,
  Crosshair,
  ListFilter,
  ArrowDownRight,
  ScanLine,
  Lightbulb,
  ChartNoAxesCombined,
} from "lucide-react";
import { api, type S } from "../shared/api";
import { roles, ms, words } from "../shared/labels";
import { CopyButton, ErrorBox, KV, Loading, go, Empty } from "../shared/ui";
import Chart from "./Chart";
import StampTrace from "./StampTrace";
import StampReview from "./StampReview";

function Inspector({
  run,
  row,
  href,
}: {
  run: string;
  row: S["Record"];
  href: string;
}) {
  const ev = useQuery({
    queryKey: ["evidence", run, row.evidence_id],
    queryFn: () =>
      api<S["Evidence"]>("runs/" + run + "/evidence/" + row.evidence_id),
  });
  const e = ev.data,
    s = e?.sample;
  return (
    <section className="card inspector">
      <div className="line pad">
        <h2>
          <ScanLine />
          证据详情
        </h2>
        <CopyButton text={href} label="复制证据链接">
          复制链接
        </CopyButton>
      </div>
      <div className="inset">
        <div className="stamp">
          <span>
            {roles[row.role]} ·{" "}
            {row.phase === "event" ? "事件窗口" : "历史窗口"}
          </span>
          <strong>
            {ms(row.log_ns)} <small>ms</small>
          </strong>
        </div>
        {ev.error ? (
          <ErrorBox error={ev.error} retry={ev.refetch} />
        ) : !e || !s ? (
          <Loading />
        ) : (
          <>
            <KV name="话题">
              <code>{e.topic}</code>
            </KV>
            <KV name="消息类型">
              <code>{e.message_type || "未知"}</code>
            </KV>
            <KV name="通道 / 序号">
              {s.channel_id} / {s.ordinal}
            </KV>
            <KV name="录制时间">
              <code>{s.log_ns} ns</code>
            </KV>
            <KV name="发布时间">
              <code>{s.publish_ns} ns</code>
            </KV>
            {s.header_ns && (
              <KV name="消息头">
                <code>{s.header_ns} ns</code>
              </KV>
            )}
            <KV name="时钟">
              {words[e.clock.domain]} · {e.clock.source}
            </KV>
            <KV name="证据 ID">
              <code title={e.evidence_id}>{e.evidence_id.slice(0, 14)}…</code>{" "}
              <CopyButton text={e.evidence_id} label="复制证据 ID" />
            </KV>
            {s.velocity && (
              <div className="values">
                <span>
                  纵向速度<b>{s.velocity.linear_x_m_s.toFixed(2)} m/s</b>
                </span>
                <span>
                  横向速度<b>{s.velocity.linear_y_m_s.toFixed(2)} m/s</b>
                </span>
                <span>
                  角速度<b>{s.velocity.angular_z_rad_s.toFixed(2)} rad/s</b>
                </span>
              </div>
            )}
            {s.monitor && <KV name="监测事件">{s.monitor.polygon_name}</KV>}
            {s.scan && (
              <KV name="有效扫描">
                {s.scan.valid_count} / {s.scan.ray_count}
              </KV>
            )}
            {s.transforms?.map((v, i) => (
              <KV key={i} name="变换">
                {v.parent} → {v.child}
              </KV>
            ))}
            <details>
              <summary>完整证据字段</summary>
              <pre>{JSON.stringify(e, null, 2)}</pre>
            </details>
          </>
        )}
      </div>
    </section>
  );
}
const metrics: Record<string, [string, string]> = {
  linear_x: ["纵向速度", "m/s"],
  linear_y: ["横向速度", "m/s"],
  angular_z: ["角速度", "rad/s"],
  steering: ["转角", "rad"],
};
export default function Evidence({
  id,
  run,
  params,
  decision,
}: {
  id: string;
  run: string;
  params: URLSearchParams;
  decision: S["Decision"];
}) {
  const metric = Object.hasOwn(metrics, params.get("metric") || "")
    ? params.get("metric")!
    : "linear_x";
  const [selection, setFilter] = useState<string | null>(null),
    [page, paginate] = useState<number | null>(null);
  const timeline = useQuery({
    queryKey: ["timeline", run, metric],
    queryFn: () =>
      api<S["Timeline"]>("runs/" + run + "/timeline?metric=" + metric),
  });
  if (timeline.error)
    return <ErrorBox error={timeline.error} retry={timeline.refetch} />;
  const data = timeline.data;
  if (!data) return <Loading />;
  const selected = data.records.find(
    (r) => r.evidence_id === (params.get("evidence") || data.focus_id),
  );
  const filter = selection ?? (selected?.phase === "history" ? "history" : "");
  const rows = data.records.filter((r) =>
    filter === "history"
      ? r.phase === "history"
      : filter
        ? r.role === filter
        : r.phase === "event",
  );
  const current =
    page ?? Math.max(0, Math.floor(rows.findIndex((r) => r === selected) / 8));
  function pick(evidence: string, axis = metric) {
    paginate(null);
    if (!rows.some((r) => r.evidence_id === evidence)) setFilter(null);
    go(id, { run, evidence, metric: axis }, true);
  }
  const href =
    location.origin +
    "/#/cases/" +
    id +
    "?run=" +
    run +
    "&evidence=" +
    selected?.evidence_id +
    "&metric=" +
    metric;
  return (
    <div className="layout">
      <div className="stack">
        <section className="card">
          <div className="line pad">
            <h2>
              <ChartNoAxesCombined />
              控制链信号
            </h2>
            <select
              aria-label="信号分量"
              value={metric}
              onChange={(e) =>
                pick(selected?.evidence_id || "", e.target.value)
              }
            >
              {Object.entries(metrics).map(([v, [label, unit]]) => (
                <option key={v} value={v}>
                  {label} ({unit})
                </option>
              ))}
            </select>
          </div>
          {!data.comparable && (
            <ErrorBox
              error={"时钟不可比，已关闭联动 · " + data.blockers.join("、")}
            />
          )}
          <Chart
            data={data}
            selected={selected}
            pick={pick}
            unit={metrics[metric][1]}
          />
          <div className="legend row">
            <Crosshair size={14} />
            点击轨道定位最近采样 · 左侧显示游标时刻及之前的最近值
          </div>
        </section>
        <StampTrace
          key={run}
          trace={data.stamp_trace}
          pick={pick}
          selected={selected?.evidence_id}
        />
        <StampReview
          links={data.stamp_links}
          selected={selected?.evidence_id}
          pick={pick}
        />
        <section className="card">
          <div className="line pad">
            <h2>
              <ListFilter />
              采样记录 <small>{rows.length}</small>
            </h2>
            <select
              aria-label="筛选记录"
              value={filter}
              onChange={(e) => {
                setFilter(e.target.value);
                paginate(null);
              }}
            >
              <option value="">事件窗口</option>
              <option value="history">历史窗口</option>
              {[...new Set(data.records.map((r) => r.role))].map((r) => (
                <option key={r} value={r}>
                  {roles[r]} · 全时段
                </option>
              ))}
            </select>
          </div>
          <div className="record th">
            <span>录制时间</span>
            <span>信号角色</span>
            <span>话题</span>
            <span>采样值</span>
          </div>
          {rows.slice(current * 8, current * 8 + 8).map((r) => (
            <button
              className="record"
              key={r.evidence_id}
              onClick={() => {
                pick(r.evidence_id);
                if (innerWidth < 950)
                  document
                    .querySelector(".inspector")
                    ?.scrollIntoView({ behavior: "smooth" });
              }}
              aria-pressed={r === selected}
            >
              <code>{ms(r.log_ns)} ms</code>
              <span>
                {roles[r.role]}
                {r.onset && <ArrowDownRight size={14} />}
              </span>
              <code title={r.topic}>{r.topic}</code>
              <span>
                {r.value != null
                  ? r.value.toFixed(2) + " " + metrics[metric][1]
                  : r.flagged
                    ? "质量提示"
                    : "查看字段"}
              </span>
              <ChevronRight size={15} />
            </button>
          ))}
          {!rows.length && <Empty>此窗口内无记录</Empty>}
          <div className="pager row">
            <button
              aria-label="上一页"
              disabled={!current}
              onClick={() => paginate(current - 1)}
            >
              <ChevronLeft size={15} />
            </button>
            {current + 1} / {Math.ceil(rows.length / 8) || 1}
            <button
              aria-label="下一页"
              disabled={(current + 1) * 8 >= rows.length}
              onClick={() => paginate(current + 1)}
            >
              <ChevronRight size={15} />
            </button>
          </div>
        </section>
      </div>
      <aside className="stack">
        {selected ? (
          <Inspector row={selected} run={run} href={href} />
        ) : (
          <ErrorBox error="当前调查中找不到这条证据，请核对记录。" />
        )}
        <section className="card advice pad">
          <h2>
            <Lightbulb />
            下一步核查
          </h2>
          <p>
            {data.instruction ||
              decision.next_steps?.map((s) => words[s] || s).join(" ") ||
              "当前调查没有额外核查建议。"}
          </p>
        </section>
      </aside>
    </div>
  );
}

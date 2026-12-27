import { useQuery } from "@tanstack/react-query";
import { useState, useEffect } from "react";
import { ArrowUpRight, GitCompareArrows, Unlink, Link2 } from "lucide-react";
import { api, type S } from "../shared/api";
import { go, ErrorBox, Loading, Empty } from "../shared/ui";
import { roles, ms, words, titles, short } from "../shared/labels";
import { Receipt, relations } from "./Handoff";
import { actions } from "./Review";
const blockers: Record<string, string> = {
  separate_trial: "独立复现实验",
  different_roles: "采集角色不同",
  different_recording: "录制文件不同",
  clock_mismatch: "时钟声明不一致或未核验",
  no_overlap: "时间窗口不重叠",
};
type Side = S["Findings"];
function Cell({
  f,
  id,
  role,
  stamp,
}: {
  f: Side;
  id: string;
  role: string;
  stamp: string;
}) {
  const a = f.anchors.find((x) => x.role === role);
  if (!a) return <span className="muted">无可引用记录</span>;
  return (
    <button
      className="anchor"
      data-linked={stamp === a.log_ns}
      title={a.topic + " · " + a.evidence_id}
      onClick={() => go(id, { run: f.run_id, evidence: a.evidence_id })}
    >
      <b>{ms(a.log_ns)} ms</b>
      <code>{a.topic}</code>
      <small>{a.count} 条</small>
      <ArrowUpRight size={14} />
    </button>
  );
}
function Matrix({ data, c }: { data: S["Comparison"]; c: S["Case"] }) {
  const { left: a, right: b } = data;
  const sides = [a, b];
  const [stamp, pin] = useState("");
  const [sync, toggle] = useState(false);
  const rows = [...new Set([...a.anchors, ...b.anchors].map((x) => x.role))];
  const dates = [
    ...new Set(sides.flatMap((s) => s.anchors.map((x) => x.log_ns))),
  ].sort((x, y) => Number(BigInt(x) - BigInt(y)));
  const info = [
    [
      "资料来源",
      (s: Side) =>
        relations[s.revision.relation] +
        " · " +
        s.revision.material.incident_id,
    ],
    ["录制摘要", (s: Side) => s.revision.material.recording_sha256],
    [
      "参数快照",
      (s: Side) => s.revision.material.parameters_sha256 || "未提供",
    ],
    ["软件版本", (s: Side) => s.software_version || "未声明"],
    ["部署配置", (s: Side) => s.config_id || "未声明"],
    ["查询时刻", (s: Side) => (s.query_ns ? ms(s.query_ns) + " ms" : "未指定")],
    [
      "变换重建",
      (s: Side) =>
        s.transform === "available" ? "录制侧可计算" : s.transform || "未重建",
    ],
    [
      "调查判断",
      (s: Side) =>
        [
          words[s.decision.verdict],
          s.decision.boundary && words[s.decision.boundary],
          titles[s.decision.reason] || s.decision.reason,
        ]
          .filter(Boolean)
          .join(" · "),
    ],
    [
      "仍需核查",
      (s: Side) =>
        s.plan?.instruction ||
        s.decision.limitations.map((l) => words[l] || l).join(" ") ||
        "无补采建议",
    ],
    [
      "人工意见",
      (s: Side) =>
        s.reviews
          .map((r) => actions[r.action] + " · " + r.actor + "　" + r.reason)
          .join(" / ") || "暂无意见",
    ],
  ] as const;
  return (
    <>
      <div className="line">
        <div className="row">
          {data.comparable ? <Link2 size={16} /> : <Unlink size={16} />}
          <b>{data.comparable ? "同一录制 · 可联动" : "独立时间轴"}</b>
          <small>
            {data.blockers.map((k) => blockers[k] || k).join(" · ")}
          </small>
        </div>
        <div className="row">
          {sync && (
            <select
              aria-label="联动时刻"
              value={stamp}
              onChange={(e) => pin(e.target.value)}
            >
              {dates.map((t) => (
                <option key={t} value={t}>
                  {ms(t)} ms
                </option>
              ))}
            </select>
          )}
          <button
            disabled={!data.comparable || !dates.length}
            aria-pressed={sync}
            onClick={() => {
              toggle(!sync);
              pin(dates[0]);
            }}
          >
            {sync ? "关闭联动" : "同步游标"}
          </button>
        </div>
      </div>
      <div className="card matrix">
        <div className="matrixRow sectionRow">
          <b>核查项目</b>
          {sides.map((s) => (
            <b key={s.run_id}>
              V{s.revision.ordinal}　{short(s.run_id)}　·　
              {s.anchors.reduce((n, x) => n + x.count, 0)} 条记录
            </b>
          ))}
        </div>
        {info.map(([title, value]) => {
          const changed = value(a) !== value(b);
          return (
            <div className="matrixRow" key={title}>
              <span>
                {title}
                {changed && <i title="两侧有变化" />}
              </span>
              {sides.map((s) => {
                const v = value(s);
                return (
                  <span key={s.run_id}>
                    {/^[a-f0-9]{64}$/.test(v) ? (
                      <code title={v}>{v.slice(0, 16)}…</code>
                    ) : (
                      v
                    )}
                  </span>
                );
              })}
            </div>
          );
        })}
        <div className="matrixRow sectionRow">
          <b>原始证据</b>
          <small>按角色查找代表采样，点击回查原记录</small>
          <small>
            {sync ? "仅突出相同时刻的采样" : "各列独立选点，不推算跨录制时差"}
          </small>
        </div>
        {rows.map((role) => (
          <div className="matrixRow" key={role}>
            <span>{roles[role] || role}</span>
            {sides.map((s) => (
              <Cell
                key={s.run_id}
                f={s}
                id={c.case_id}
                role={role}
                stamp={sync ? stamp : ""}
              />
            ))}
          </div>
        ))}
      </div>
      {sides
        .filter((s) => s.revision.handoff)
        .map((s) => (
          <section className="card pad" key={s.run_id}>
            <h2>V{s.revision.ordinal} · 交接记录</h2>
            <p>{s.revision.reason}</p>
            <Receipt c={c} r={s.revision} />
          </section>
        ))}
    </>
  );
}
export function Compare({
  d,
  params,
  run,
}: {
  d: S["Detail"];
  params: URLSearchParams;
  run: string;
}) {
  const c = d.case,
    id = c.case_id;
  const options = c.revisions.flatMap((r) =>
    r.runs
      .filter((l) => d.completed_runs.includes(l.run_id))
      .map((l) => ({
        id: l.run_id,
        label: "V" + r.ordinal + " · " + short(l.run_id),
        source: r.source_run_id,
      })),
  );
  const right =
    params.get("right") ??
    (d.completed_runs.includes(run) ? run : options.at(-1)?.id || "");
  const source = options.find((x) => x.id === right)?.source;
  const left =
    params.get("left") ??
    (source && d.completed_runs.includes(source)
      ? source
      : options.filter((x) => x.id !== right).at(-1)?.id || "");
  const valid =
    left !== right && [left, right].every((x) => d.completed_runs.includes(x));
  const q = useQuery({
    queryKey: ["compare", id, c.version, left, right],
    queryFn: () =>
      api<S["Comparison"]>(
        "cases/" + id + "/compare?left=" + left + "&right=" + right,
      ),
    enabled: valid,
  });
  const missingPair = !params.has("left") || !params.has("right");
  useEffect(() => {
    if (valid && missingPair)
      go(id, { view: "compare", run, left, right }, true);
  }, [id, valid, missingPair, run, left, right]);
  if (options.length < 2 && !params.has("left") && !params.has("right"))
    return (
      <section className="card">
        <Empty>
          <GitCompareArrows />
          <h2>还需要一次已完成的调查</h2>
          <p>可在人工复核中追加资料，完成调查后对照两侧的判断与原始证据。</p>
        </Empty>
      </section>
    );
  return (
    <div className="stack">
      <div className="line">
        <div className="row">
          <h2>
            <GitCompareArrows />
            版本对照
          </h2>
          {[left, right].map((v, i) => (
            <select
              aria-label={i ? "右侧调查" : "左侧调查"}
              key={i}
              value={v}
              onChange={(e) =>
                go(id, {
                  view: "compare",
                  run,
                  left: i ? left : e.target.value,
                  right: i ? e.target.value : right,
                })
              }
            >
              {options.map((x) => (
                <option key={x.id} value={x.id}>
                  {x.label}
                </option>
              ))}
            </select>
          ))}
        </div>
        <small>橙点表示两侧内容有变化 · 软件版本取自事件清单</small>
      </div>
      {!valid ? (
        <ErrorBox error="请选择本工单中两次不同的已完成调查。" />
      ) : q.error ? (
        <ErrorBox error={q.error} retry={q.refetch} />
      ) : q.data ? (
        <Matrix key={left + right} data={q.data} c={c} />
      ) : (
        <Loading />
      )}
    </div>
  );
}

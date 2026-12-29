import { useState } from "react";
import { Route } from "lucide-react";
import type { S } from "../shared/api";
import { roles } from "../shared/labels";
import "../stamp-trace.css";

const symptoms = {
  repeated: "同戳同值",
  changed: "同戳不同值",
  unknown: "运动值缺失",
  header_regression: "消息头倒退",
  log_regression: "录制时间倒退",
  publish_regression: "发布时间倒退",
  log_conflict: "录制时刻冲突",
};

function explain(path: S["StampPath"]) {
  const from = roles[path.checked_role];
  const next = path.stages[1] && roles[path.stages[1].role];
  const start = path.stages[0];
  const advance =
    path.divergence && start.first.header_ns && start.second?.header_ns
      ? span(
          String(
            BigInt(start.second.header_ns) - BigInt(start.first.header_ns),
          ),
        )
      : "";
  const notes: Record<S["StampPath"]["outcome"], string> = {
    input_repeat:
      "入口已出现相同的重复时间戳。继续核查入口发布者和更早的输入。",
    downstream_repeat: `${from}的消息头时间推进了 ${advance}，${next}仍沿用前一时刻。优先核对两者之间的重采样和时间戳赋值。`,
    single_input: `两次输出前最近的${from}是同一帧。核对输入输出频率与丢帧统计，无法区分重采样和漏录。`,
    different_stamp: `${from}与下游第一帧的时间戳不同。核对改写策略或补充消息标识。`,
    clock_blocked:
      "录制时钟不可比，暂停跨节点对齐。先核查时钟域、记录来源和写入顺序。",
    missing_stage: `缺少${from}，无法跨过这一级追溯。请检查映射并补录。`,
    missing_header: `${from}缺少有效消息头。请补录带时间戳的指令。`,
    unverified_header_clock: `尚未确认${from}的消息头与录制时钟同源。请先核查时钟配置。`,
    insufficient_history: `首帧之前缺少${from}。扩大历史窗口再检查。`,
    ambiguous_order: `${from}存在并列的录制时刻，无法判断先后。请补充接收顺序。`,
    multiple_inputs: `两次输出之间存在多条${from}。需要消息标识才能排除其他候选。`,
    sample_gap: `${from}的间隔超出本次比较上限。核查发布频率与录制丢帧。`,
    invalid_motion: `${from}缺少可比较运动值。请核对消息解码和字段映射。`,
    future_header: `${from}的消息头晚于录制时间。请核对时钟偏差。`,
  };
  return notes[path.outcome];
}

function span(ns: string) {
  const value = BigInt(ns);
  if (value % 1000000n === 0n) return String(value / 1000000n) + " ms";
  return (
    String(value / 1000000n) +
    "." +
    String(value % 1000000n)
      .padStart(6, "0")
      .replace(/0+$/, "")
      .padEnd(1, "0") +
    " ms"
  );
}

export default function StampTrace({
  trace,
  pick,
  selected,
}: {
  trace: S["StampTrace"] | null;
  pick: (id: string) => void;
  selected?: string;
}) {
  const [choice, choose] = useState(0);
  if (!trace?.paths.length) return null;
  const path = trace.paths[choice] || trace.paths[0];
  const ordered = path.outcome === "input_repeat" || !!path.divergence;
  const frame = (row: S["CommandFrame"]) => (
    <button
      type="button"
      aria-pressed={selected === row.evidence_id}
      onClick={() => pick(row.evidence_id)}
      title={"录制时间 " + row.log_ns + " ns"}
    >
      <small>#{row.ordinal}</small>
      <code>{row.header_ns === null ? "无消息头" : row.header_ns}</code>
    </button>
  );
  return (
    <section className="card stamp-trace">
      <div className="line pad">
        <h2>
          <Route />
          跨节点时间戳溯源
        </h2>
        <small>间隔上限 {span(trace.max_gap_ns)}</small>
      </div>
      <div className="st-body">
        <select
          aria-label="选择时间戳异常组"
          value={choice}
          onChange={(e) => choose(Number(e.target.value))}
        >
          {trace.paths.map((p, i) => (
            <option key={i} value={i}>
              {i + 1} / {trace.paths.length}　{roles[p.signal]} ·{" "}
              {symptoms[p.trigger]} · {p.count} 对
            </option>
          ))}
        </select>
        <div className={ordered ? "st-note" : "st-note pending"}>
          <b>
            {path.divergence
              ? "上下游消息头出现分歧"
              : ordered
                ? "入口已重复"
                : "证据不足，需复核"}
          </b>
          <p>{explain(path)}</p>
        </div>
        <div className="st-row st-head">
          <span>指令链</span>
          <span>前帧消息头 · ns</span>
          <span>后帧消息头 · ns</span>
        </div>
        {path.stages.map((s, i) => (
          <div
            key={s.role}
            className={
              "st-row" + (path.divergence && i === 1 ? " st-mark" : "")
            }
          >
            <div>
              <b>{roles[s.role]}</b>
              <small>
                {s.motion_changed === null
                  ? "无法比较"
                  : s.motion_changed
                    ? "运动值变化"
                    : "运动值相同"}
              </small>
            </div>
            {frame(s.first)}
            {s.second ? frame(s.second) : <small>仅一帧可查</small>}
          </div>
        ))}
        <p className="muted">
          每组展示首例，点击可查原始帧。按录制顺序匹配，无法单凭时间戳确认消息传递或停车原因。
        </p>
      </div>
    </section>
  );
}

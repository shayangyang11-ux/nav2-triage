import type { S } from "../shared/api";
import { go } from "../shared/ui";
import { ArrowRight, ScanSearch } from "lucide-react";

type Feedback = S["HypothesisReview"];
const status: Record<Feedback["assessment"], string> = {
  supported: "支持",
  partial: "部分支持",
  conflict: "冲突",
  insufficient: "证据不足",
};
const reasons: Record<Feedback["reason"], string> = {
  no_anchor: "本计划未绑定可核验的监控事件，无法将窗口结果对应到原调查。",
  uncertain_observation: "原调查无法确认事件时的扫描时效。",
  missing_history: "事件前缺少可比的相邻扫描。",
  clock_regression: "原始或推演时间戳出现回退。",
  event_fresh: "原调查显示事件时扫描仍然有效。",
  header_advanced:
    "事件前最后一条消息时间戳已推进，调整其他重复记录不会改变此时的年龄。",
  unverified_control: "窗口太短，断流对照未触发超时。",
  grid_missed_event: "事件前的检查点未捕获对应扫描的超时。",
  residual_timeout: "调整后消息年龄降低，但仍超时。",
  near_threshold: "调整后的年龄落入时间对齐误差范围。",
  mixed_window: "事件时超时消失，但窗口中仍有其他异常或剩余超时。",
  repeat_cleared:
    "调整后事件时的扫描恢复有效，窗口超时全部消失，断流对照仍触发超时。",
};
const actions: Record<Feedback["next_check"], string> = {
  collect_monitor_scan: "补采监控事件和前序扫描。",
  check_clock: "检查时钟同步、乱序和消息转发。",
  check_other_sources: "复核坐标变换和其他启用的观测源。",
  check_transport: "核对源端采样时间、队列积压和传输记录。",
  extend_window: "扩大事件窗口以覆盖断流超时。",
  check_sampling: "复核采样步长和时钟对齐误差。",
  review_original: "对照原始扫描和监控记录，人工复核其他观测源与坐标变换。",
};
const ms = (ns: string) => Number(ns) / 1e6 + " ms";
export default function HypothesisReview({
  value,
  id,
}: {
  value: Feedback;
  id: string;
}) {
  const a = value.anchor;
  const run = value.run_id;
  const open = (evidence: string) => go(id, { run, evidence });
  return (
    <section
      className="xp-feedback"
      aria-label="假设复核"
      data-state={value.assessment}
    >
      <div className="line">
        <h2>
          <ScanSearch />
          假设复核 <span className="xp-flag">{status[value.assessment]}</span>
        </h2>
        <small>
          {value.origin === "investigation_lead"
            ? "原调查线索"
            : "实验追加假设"}{" "}
          · 录制时间模型
        </small>
      </div>
      <h3>重复时间戳能否解释监控事件时的扫描超时？</h3>
      {a && value.offset_ns && value.adjusted_age_ns && (
        <div className="xp-basis">
          <span>
            原调查 · 扫描
            {
              { stale: "超时", fresh: "有效", uncertain: "未确认" }[
                a.scan_state
              ]
            }
          </span>
          <span>事件 +{ms(value.offset_ns)}</span>
          <span>
            消息年龄{" "}
            <b>
              {ms(a.observed_age_ns)} → {ms(value.adjusted_age_ns)}
            </b>
          </span>
          <span>
            阈值 {ms(value.timeout_ns)} · 对齐容差 {ms(a.alignment_ns)}
          </span>
        </div>
      )}
      <p>{reasons[value.reason]}</p>
      <p>
        <b>建议</b>　{actions[value.next_check]}
      </p>
      <div className="row">
        {a && (
          <>
            <button onClick={() => open(a.monitor_id)}>查看监控事件</button>
            <button onClick={() => open(a.scan_id)}>查看事件前扫描</button>
            {a.previous_scan_id && (
              <button onClick={() => open(a.previous_scan_id!)}>
                查看上一条扫描
              </button>
            )}
          </>
        )}
        <button onClick={() => go(id, { run, view: "review" })}>
          进入人工复核 <ArrowRight size={14} />
        </button>
      </div>
      <small>实车根因未确认。原调查保持不变，等待人工复核。</small>
    </section>
  );
}

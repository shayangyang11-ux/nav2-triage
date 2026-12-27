import { useState } from "react";
import { Crosshair, ArrowUpRight } from "lucide-react";
import type { S } from "../shared/api";
import { go } from "../shared/ui";
import "../field.css";

const sources = {
  operator: "现场人员",
  video: "视频",
  external_log: "独立日志",
  synthetic: "合成标注",
};
const observations = {
  stopped: "运动后停车",
  moving: "持续运动",
  unknown: "无法判定",
};
const comparisons = {
  agrees: "现象一致",
  conflicts: "存在冲突",
  insufficient: "证据不足",
  unreferenced: "未提供对照",
};
const cautions: Record<string, string> = {
  offline_replay: "离线回放",
  synthetic_reference: "合成标注",
  quality_findings: "采集质量有提示",
  diagnosis_inconclusive: "诊断证据不足",
  partial_capture: "录制不完整",
  time_not_comparable: "时序不可比",
  unverified_odometry: "里程计来源未核实",
  odometry_quality: "里程计采集质量异常",
  motion_unresolved: "未识别连续运动或停车",
};
const second = 1000000000n;
function seconds(ns: bigint) {
  const fraction = String(ns % second)
    .padStart(9, "0")
    .replace(/0+$/, "");
  return String(ns / second) + (fraction ? "." + fraction : "");
}
function duration(value: string) {
  const [whole, fraction = ""] = value.split(".");
  return BigInt(whole) * second + BigInt(fraction.padEnd(9, "0"));
}
const decimal = "[0-9]{1,11}([.][0-9]{1,9})?";

export function ContextForm({
  capture,
  limited,
  busy,
  submit,
}: {
  capture: S["CaptureOrigin"];
  limited: boolean;
  busy: boolean;
  submit: (value: S["FieldContext"]) => void;
}) {
  const original = capture.field_context;
  const span = capture.recording_window!;
  const origin = BigInt(span.start_ns);
  const end = BigInt(span.end_ns);
  const window = original?.window ?? span;
  const [motion, select] = useState<string>(original?.reference?.motion || "");
  const [issue, setIssue] = useState("");
  return (
    <form
      id="incident"
      onSubmit={(event) => {
        event.preventDefault();
        const data = new FormData(event.currentTarget);
        const field = (name: string) => String(data.get(name) || "").trim();
        const start = origin + duration(field("start"));
        const until = origin + duration(field("end"));
        const history = duration(field("history"));
        if (start >= until || until > end || start - history < origin) {
          setIssue("请检查起止顺序。事件和前置记录都必须在录制区间内。");
          return;
        }
        setIssue("");
        submit({
          schema_version: "field-context/v1",
          archive_sha256: capture.archive_sha256,
          window: { start_ns: String(start), end_ns: String(until) },
          history_ns: String(history),
          software_version: field("software") || null,
          goal_id: field("goal") || null,
          observation_header_on_log_clock: data.has("aligned"),
          source_timeout_ns: field("timeout")
            ? String(duration(field("timeout")))
            : null,
          reference: motion
            ? {
                source: field("source") as S["MotionReference"]["source"],
                motion: motion as S["MotionReference"]["motion"],
                reference_id: field("ref"),
              }
            : null,
        });
      }}
    >
      <fieldset disabled={busy}>
        <legend>
          <Crosshair size={16} /> 调查时间段
        </legend>
        {limited && (
          <p className="hint uncertain">
            全量记录超过 10,000 条采样上限。请缩小调查时间段，无需再次上传。
          </p>
        )}
        <p>
          从首条消息起算，结束时刻不计入窗口。可用范围 0 –{" "}
          {seconds(end - origin)} 秒。
        </p>
        <div className="timeInputs">
          <label>
            开始 / 秒
            <input
              name="start"
              inputMode="decimal"
              required
              pattern={decimal}
              defaultValue={seconds(BigInt(window.start_ns) - origin)}
            />
          </label>
          <label>
            结束 / 秒
            <input
              name="end"
              inputMode="decimal"
              required
              pattern={decimal}
              defaultValue={seconds(BigInt(window.end_ns) - origin)}
            />
          </label>
          <label>
            前置历史 / 秒
            <input
              name="history"
              inputMode="decimal"
              required
              pattern={decimal}
              defaultValue={seconds(BigInt(original?.history_ns || "0"))}
            />
          </label>
        </div>
        <h3>独立运动记录</h3>
        <p>仅供诊断完成后对照。请按所选窗口填写，参考编号无需包含个人信息。</p>
        <label>
          观察到的现象
          <select
            name="motion"
            value={motion}
            onChange={(e) => select(e.target.value)}
          >
            <option value="">暂无独立记录</option>
            <option value="stopped">运动后停车</option>
            <option value="moving">持续运动</option>
          </select>
        </label>
        {motion && (
          <div className="refInputs">
            <label>
              记录来源
              <select
                name="source"
                defaultValue={
                  original?.reference?.source ??
                  (capture.mode === "offline_replay" ? "synthetic" : "operator")
                }
              >
                {Object.entries(sources).map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              参考编号
              <input
                name="ref"
                required
                maxLength={96}
                pattern="[a-zA-Z0-9][a-zA-Z0-9._\-]*"
                placeholder="如 EVT-001"
                defaultValue={original?.reference?.reference_id}
              />
            </label>
          </div>
        )}
        <details open={!!original}>
          <summary>现场配置与时钟依据 · 选填</summary>
          <label>
            软件版本
            <input
              name="software"
              pattern="[a-zA-Z0-9_.+\/\-]{1,96}"
              defaultValue={original?.software_version || ""}
            />
          </label>
          <label>
            目标 UUID
            <input
              name="goal"
              pattern="[0-9a-f]{32}"
              placeholder="32 位小写十六进制，无连字符"
              defaultValue={original?.goal_id || ""}
            />
          </label>
          <label>
            观测源生效超时 / 秒
            <input
              name="timeout"
              pattern={decimal}
              inputMode="decimal"
              placeholder="未知请留空，0 表示禁用"
              defaultValue={
                original?.source_timeout_ns
                  ? seconds(BigInt(original.source_timeout_ns))
                  : ""
              }
            />
          </label>
          <label className="aligned">
            <input
              name="aligned"
              type="checkbox"
              defaultChecked={original?.observation_header_on_log_clock}
            />
            已核实观测消息头和录制时间使用同一时钟
          </label>
          <p>未核实时请保持未勾选。时钟声明会影响扫描过期判断。</p>
        </details>
        {issue && (
          <div className="error" role="alert">
            {issue}
          </div>
        )}
      </fieldset>
    </form>
  );
}

export function FieldComparison({
  result,
  context,
  id,
  run,
}: {
  result: S["FieldCheck"];
  context: S["FieldContext"];
  id: string;
  run: string;
}) {
  const ref = context.reference;
  const anchor = result.evidence_id;
  return (
    <section className={"fieldCompare " + result.comparison}>
      <div className="line">
        <b>运动现象对照</b>
        <strong>{comparisons[result.comparison]}</strong>
      </div>
      <div className="line">
        <span>
          {ref ? sources[ref.source] + " · " + ref.reference_id : "独立记录"}
        </span>
        <b>{ref ? observations[ref.motion] : "未提供"}</b>
      </div>
      <div className="line">
        <span>里程计反馈</span>
        <b>{observations[result.odometry]}</b>
      </div>
      <small>
        事件 {result.event_messages} 条 · 前置 {result.history_messages} 条
      </small>
      {result.cautions.length > 0 && (
        <p>{result.cautions.map((c) => cautions[c] || c).join(" · ")}</p>
      )}
      <small>仅核对窗口内运动现象，不能确认根因或实车验收。</small>
      {anchor && (
        <button
          className="link"
          type="button"
          onClick={() => go(id, { run, evidence: anchor })}
        >
          查看里程计证据 <ArrowUpRight size={14} />
        </button>
      )}
    </section>
  );
}

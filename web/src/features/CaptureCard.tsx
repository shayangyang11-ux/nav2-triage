import { FileArchive, AlertTriangle } from "lucide-react";
import type { S } from "../shared/api";
import "../capture.css";

const flags: Record<string, string> = {
  header_repeated: "消息头时间戳重复",
  header_regression: "消息头时间回退",
  header_unreadable: "无法读取消息头",
  header_zero: "消息头时间戳为零",
  log_clock_regression: "录制时间回退",
  recording_clock_regression: "跨通道录制时间回退",
  partial_capture: "采集未完整结束",
  recovered_recording: "录制由中断文件恢复",
  quality_unavailable: "缺少质量报告",
  context_only: "仅作背景资料",
  no_messages: "没有消息",
  suspected_gap: "疑似缺帧",
  trailing_silence: "尾段无消息",
  publisher_missing: "缺少发布方",
  transport_interrupted: "通信中断",
  pre_window_truncated: "触发前窗口截断",
  post_window_truncated: "触发后窗口截断",
  window_not_triggered: "窗口未触发",
  window_backpressure: "窗口写入阻塞",
  disk_reserve: "已达到预留磁盘空间",
  disk_unavailable: "存储不可用",
  payload_limit: "消息总量达到上限",
  frame_exceeds_buffer: "单帧超过缓存上限",
  qos_changed: "QoS 发生变化",
  qos_unknown: "QoS 未知",
  qos_incompatible: "QoS 不兼容",
  middleware_loss: "中间件报告丢失",
};

function describe(finding: string) {
  const [key, topic] = finding.split(":");
  return [flags[key] || key, topic].filter(Boolean).join(" · ");
}

export function CaptureCard({
  capture: c,
}: {
  capture?: S["CaptureOrigin"] | null;
}) {
  if (!c) return null;
  const partial = c.state === "partial" || c.origin === "recovery";
  const warning = partial || c.findings.length > 0;
  return (
    <section
      aria-label="采集来源"
      className={"captureCard" + (warning ? " needsReview" : "")}
    >
      <div className="captureLine">
        <FileArchive size={17} />
        <b>{c.mode === "ros2" ? "ROS 2 现场采集" : "离线回放"}</b>
        <span>
          {c.origin === "recovery"
            ? "中断恢复 · 部分证据"
            : partial
              ? "部分证据"
              : "录制已完成"}
        </span>
        <span>{c.messages.toLocaleString("zh-CN")} 条消息</span>
      </div>
      {!!c.findings.length && (
        <div className="captureLine flag">
          <AlertTriangle size={15} />
          {describe(c.findings[0])}
          {c.findings.length > 1 && <span>共 {c.findings.length} 条提示</span>}
        </div>
      )}
      {c.follow_up && (
        <div>
          原调查 <code>{c.follow_up.run_id}</code>
        </div>
      )}
      {c.field_context && (
        <div className="fieldWindow">
          <b>事件窗口</b>{" "}
          <code>
            {c.field_context.window.start_ns} – {c.field_context.window.end_ns}{" "}
            ns
          </code>
          <div>
            前置 {c.field_context.history_ns} ns ·{" "}
            {c.field_context.reference ? "已登记运动对照" : "未登记运动对照"}
          </div>
        </div>
      )}
      <details>
        <summary>任务与校验详情 · ZIP {c.archive_sha256.slice(0, 12)}…</summary>
        <dl>
          <dt>任务标识</dt>
          <dd>{c.task_id}</dd>
          {c.field_context && (
            <>
              <dt>软件版本</dt>
              <dd>{c.field_context.software_version || "未提供"}</dd>
              <dt>导航目标</dt>
              <dd>{c.field_context.goal_id || "未指定"}</dd>
              <dt>观测源超时</dt>
              <dd>
                {c.field_context.source_timeout_ns
                  ? c.field_context.source_timeout_ns + " ns"
                  : "未声明"}
              </dd>
              <dt>观测时钟</dt>
              <dd>
                {c.field_context.observation_header_on_log_clock
                  ? "已声明同源"
                  : "未核实"}
              </dd>
            </>
          )}
          <dt>设备配置</dt>
          <dd>
            {c.external_target_sha256
              ? "外部提供 · 已匹配"
              : "包内提供 · 已匹配"}
          </dd>
          <dt>ZIP SHA-256</dt>
          <dd>{c.archive_sha256}</dd>
          <dt>任务 SHA-256</dt>
          <dd>{c.task_sha256}</dd>
          {c.follow_up && (
            <>
              <dt>计划 SHA-256</dt>
              <dd>{c.follow_up.plan_sha256}</dd>
            </>
          )}
        </dl>
        {c.findings.map((f) => (
          <div key={f}>
            {describe(f)} <code>{f}</code>
          </div>
        ))}
      </details>
    </section>
  );
}

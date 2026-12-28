import { useState } from "react";
import { ExternalLink } from "lucide-react";
import type { S } from "../../shared/api";
import { ErrorBox } from "../../shared/ui";
import { Metrics, ms, type Job } from "./presentation";
import NavigationLab from "../NavigationLab";
import HypothesisReview from "../HypothesisReview";
import TimingComparison from "../TimingComparison";
import TimingPatterns from "../TimingPatterns";

export default function Outcome({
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

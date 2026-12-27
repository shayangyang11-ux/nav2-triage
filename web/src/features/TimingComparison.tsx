import type { S } from "../shared/api";

type Comparison = S["TimingComparison"];
const findings: Record<Comparison["finding"], string> = {
  not_reproduced: "原记录未复现超时。请核对事件窗口和检查步长。",
  no_repeat: "未发现连续重复的时间戳。请检查到达间隔和传输延迟。",
  clock_regression: "原始或推演时间戳发生回退。请先核对时钟与乱序消息。",
  short_window: "窗口过短，断流对照无法超过阈值。请扩大窗口后复核。",
  unchanged: "调整重复时间戳后超时数不变。请核查其他延迟来源。",
  partial: "调整后仍有超时。请结合到达间隔继续核查。",
  cleared: "调整后本窗口内的超时全部消失。建议核对源端时间戳与转发记录。",
};

export default function TimingComparison({ value }: { value: Comparison }) {
  const rows = [
    ["原始记录", value.baseline],
    ["调整重复时间戳", value.candidate],
    ["正常对照", value.normal],
    ["断流对照", value.blackout],
  ] as const;
  return (
    <section className="xp-comparison" aria-label="时间戳对照">
      <div className="line">
        <h2>重复时间戳会影响超时判定吗？</h2>
        <small>离线推演 · 每组 {value.baseline.ticks} 个检查点</small>
      </div>
      <p>
        在副本中调整 {value.repeated_scans}{" "}
        条连续重复记录，保留每段首条消息的到达延迟。到达时刻和阈值不变。
      </p>
      <div className="xp-compare-scroll">
        <table>
          <thead>
            <tr>
              <th>输入</th>
              <th>超时检查点</th>
              <th>其中到达也超时</th>
              <th>最大年龄</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(([label, result]) => (
              <tr key={label}>
                <th scope="row">{label}</th>
                <td>
                  <div className="xp-count">
                    <span aria-hidden="true">
                      <i
                        style={{
                          width:
                            (result.stale_ticks / result.ticks) * 100 + "%",
                        }}
                      />
                    </span>
                    {result.stale_ticks}
                  </div>
                </td>
                <td>{result.arrival_gap_ticks}</td>
                <td>{Number(result.max_age_ns) / 1e6} ms</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="xp-interpretation">
        <b>减少 {value.removed_ticks} 个超时检查点</b>　
        {findings[value.finding]}
      </p>
      <small>
        正常对照在每个检查点提供新消息，断流对照仅在起点提供一条。两组均为合成输入。结果不能证明实车修复有效。
      </small>
    </section>
  );
}

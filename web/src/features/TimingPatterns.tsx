import type { S } from "../shared/api";

const entries: Record<S["TimingGroup"]["pattern"], [string, string]> = {
  repeated_header: [
    "时间戳重复",
    "相邻消息的时间戳相同。对照源端采样与转发记录。",
  ],
  late_on_arrival: [
    "到达时已超时",
    "时间戳在推进。核对源端时钟、队列积压和链路延迟。",
  ],
  arrival_gap: [
    "录制到达中断",
    "距上次到达已超过阈值。核对发布端、订阅端与录制完整性。",
  ],
  clock_regression: [
    "时间戳回退",
    "尚未超过回退前的最大时间戳。先检查时钟和乱序消息。",
  ],
  unresolved: [
    "证据不足",
    "没有可比的前一条消息，或到达后才过期。检查更早的记录与发布周期。",
  ],
};

const ms = (ns: string) => Number(ns) / 1e6 + " ms";

export default function TimingPatterns({
  value,
}: {
  value: S["TimingPatterns"];
}) {
  return (
    <section className="xp-patterns" aria-label="超时现象分解">
      <div className="line">
        <h2>超时现象分解</h2>
        <small>
          {value.stale_ticks} 个超时检查点 · 阈值 {ms(value.timeout_ns)}
        </small>
      </div>
      {!value.groups.length ? (
        <p>本窗口未复现超时。请核对采样步长与事件范围。</p>
      ) : (
        <>
          {value.groups.map(({ pattern, ticks, runs, first }) => (
            <article key={pattern} data-pattern={pattern}>
              <div className="line">
                <h3>{entries[pattern][0]}</h3>
                <b>
                  {ticks} 个检查点 · {runs} 段
                </b>
              </div>
              <p>{entries[pattern][1]}</p>
              <dl>
                <div>
                  <dt>首次出现</dt>
                  <dd>+{ms(first.offset_ns)}</dd>
                </div>
                <div>
                  <dt>到达时消息年龄</dt>
                  <dd>{ms(first.age_at_arrival_ns)}</dd>
                </div>
                <div>
                  <dt>距上次到达</dt>
                  <dd>{ms(first.since_arrival_ns)}</dd>
                </div>
                <div>
                  <dt>检查时消息年龄</dt>
                  <dd>{ms(first.age_ns)}</dd>
                </div>
              </dl>
            </article>
          ))}
          <small>
            每类展示首个检查点，时间从窗口起点算起。连续段数不等于故障次数。仅凭录制侧时序无法认定传输故障或硬件停机。
          </small>
        </>
      )}
    </section>
  );
}

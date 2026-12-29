import { ClockAlert } from "lucide-react";
import type { S } from "../shared/api";
import { roles } from "../shared/labels";
import "../stamp-review.css";

const axis = { log: "录制时间", publish: "发布时间", header: "消息头时间" };
const labels = {
  repeated: "同戳同值",
  changed: "同戳不同值",
  regression: "时间倒退",
  invalid: "缺失或无效",
  unknown: "同戳，数值缺失",
};
const priority = {
  changed: 0,
  regression: 1,
  invalid: 2,
  unknown: 3,
  repeated: 4,
};

function difference(f: S["StampFinding"]) {
  const a = f.before?.values,
    b = f.after.values;
  if (f.kind === "changed" && a && b && a.length === b.length) {
    const names =
      b.length === 2 ? ["速度", "转角"] : ["纵向", "横向", "角速度"];
    const units = b.length === 2 ? ["m/s", "rad"] : ["m/s", "m/s", "rad/s"];
    return b.map((v, i) => {
      if (v === a[i]) return null;
      const rounded = a[i].toFixed(6) !== v.toFixed(6);
      return (
        <div
          className="stamp-diff"
          key={i}
          title={a[i] + " → " + v + " " + units[i]}
        >
          <span>{names[i]}</span>
          <code>{rounded ? a[i].toFixed(6) : a[i]}</code>
          <span>→</span>
          <code>{rounded ? v.toFixed(6) : v}</code>
          <small>{units[i]}</small>
        </div>
      );
    });
  }
  if (f.kind === "regression" && f.before?.ns && f.after.ns)
    return (
      "回退 " + (BigInt(f.before.ns) - BigInt(f.after.ns)).toString() + " ns"
    );
  if (f.kind === "unknown") return "缺少运动分量，无法判断两条记录是否相同。";
  if (f.kind === "invalid") return "此帧无法用于这条时间轴的比较。";
  return "可比较的运动分量相同，保留两条记录。";
}

export default function StampReview({
  links,
  pick,
  selected,
}: {
  links: S["StampLink"][];
  pick: (id: string) => void;
  selected?: string;
}) {
  if (!links?.length) return null;
  const sorted = [...links].sort(
    (a, b) => priority[a.finding.kind] - priority[b.finding.kind],
  );
  const warning = sorted[0].finding.kind !== "repeated";
  return (
    <section className="card stamp-review">
      <div className="line pad">
        <h2>
          <ClockAlert />
          时间戳复核
        </h2>
        <small>{links.length} 组记录</small>
      </div>
      <p>
        按同一信号的录制顺序核对历史与事件窗口。每组展示首例，点击序号查看原始证据。
      </p>
      {sorted.map(({ finding: f, before_id, after_id }, i) => (
        <details
          key={[f.signal, f.axis, f.kind].join("/")}
          open={warning && i === 0}
        >
          <summary>
            <span>
              {roles[f.signal] || f.signal} · {axis[f.axis]}
            </span>
            <b className={f.kind === "repeated" ? "normal" : ""}>
              {labels[f.kind]}
            </b>
            <span>
              {f.count} {f.kind === "invalid" ? "帧" : "对"}
            </span>
          </summary>
          <div className="stamp-witness">
            {f.before && before_id && (
              <button
                type="button"
                aria-pressed={selected === before_id}
                onClick={() => pick(before_id)}
              >
                前帧 #{f.before.index}
                <code>{f.before.ns} ns</code>
              </button>
            )}
            <button
              type="button"
              aria-pressed={selected === after_id}
              onClick={() => pick(after_id)}
            >
              {f.before ? "后帧" : "原帧"} #{f.after.index}
              <code>{f.after.ns === null ? "未记录" : f.after.ns + " ns"}</code>
            </button>
          </div>
          <div className="stamp-change">{difference(f)}</div>
          {f.kind === "changed" && (
            <p>
              {f.axis === "log"
                ? "录制时刻一致，无法判定变化先后，已暂停停车归因。"
                : "保留两帧。请结合上下游指令和录制时间判断是否发生重采样。"}
            </p>
          )}
        </details>
      ))}
    </section>
  );
}

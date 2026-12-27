import type { S } from "../shared/api";
import { useState } from "react";
import { Route, Download } from "lucide-react";

const decisions: Record<S["Choice"], string> = {
  test_stamp: "检验时间戳冻结是否触发超时",
  test_delivery: "检验消息断流是否产生相同停车信号",
  compare_default: "按原定阈值运行对照",
  compare_alternate: "改用备选阈值运行对照",
  collect_headers: "补采传感器时间戳与接收时间",
  collect_transport: "补采发布端与订阅端的传输记录",
  inspect_motion: "检查控制器输出和位移记录",
  inspect_sources: "检查其他观测源及坐标变换",
  repeat_build: "在相同软件版本下重做对照",
};
const phases: Record<S["Phase"], string> = {
  hypothesis: "选择假设",
  contrast: "调整实验",
  followup: "后续取证",
};
const sources = ["时效复核", "实验 A", "实验 B"];
const money = (amount: number) => "¥" + (amount / 1e6).toFixed(6);
export const alternate = (ms: number) =>
  ms === 800 ? 700 : ms === 700 ? 800 : ms === 500 ? 400 : 500;

function download(job: S["Campaign"]) {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(job, null, 2)], { type: "application/json" }),
  );
  const link = document.createElement("a");
  link.href = url;
  link.download = "navigation-campaign.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export default function NavigationAdvisor({
  plan,
  job,
  locked,
  approve,
}: {
  plan: S["PairPlan"];
  job: S["Campaign"] | null;
  locked: boolean;
  approve: () => void;
}) {
  const [consent, setConsent] = useState(false);
  const spec = plan.advisor;
  if (!spec) return null;
  const cloud = spec.provider !== "offline";
  const steps = job?.decisions ?? [];
  const total = steps.reduce<number>(
    (n, d) => n + d.charged_microcny,
    job?.pending_microcny ?? 0,
  );
  const tokens = steps.reduce(
    (n, d) => n + (d.usage ? d.usage.input_tokens + d.usage.output_tokens : 0),
    0,
  );
  const unsettled =
    !!job?.pending_microcny ||
    job?.issue === "decision_unsettled" ||
    steps.some((d) => !d.usage);
  return (
    <section className="na" aria-label="Agent 实验规划">
      <div className="line">
        <h3>
          <Route size={16} />
          Agent 实验规划
        </h3>
        <small>{cloud ? spec.model : "本地规则 · 不调用云端"}</small>
      </div>
      {!job ? (
        <>
          <p>
            根据时效证据选择假设，完成 A 后再决定 B 使用{" "}
            <b>
              {plan.thresholds_ms[1]} 或 {alternate(plan.thresholds_ms[1])} ms
            </b>
            。证据不足时停止并给出补采项。最多两轮仿真、三次决策。
          </p>
          {cloud && (
            <div className="na-consent">
              <p>
                仅将阈值、相对时长、帧数、验收状态、假设、选项和临时引用发送至{" "}
                {spec.endpoint}。每次最多 {spec.input_limit} 输入和{" "}
                {spec.output_limit} 输出 token，按项目配置预留{" "}
                {money(spec.max_microcny)}，实际计费以服务商为准。
              </p>
              <label>
                <input
                  type="checkbox"
                  checked={consent}
                  onChange={(e) => setConsent(e.target.checked)}
                />{" "}
                同意本次实验向 {spec.model} 发送上述摘要并产生费用
              </label>
            </div>
          )}
          <button disabled={locked || (cloud && !consent)} onClick={approve}>
            {cloud ? "批准云端规划" : "批准离线规划"}
          </button>
        </>
      ) : (
        <>
          <ol className="na-steps">
            {steps.map((step, i) => {
              const obs = step.observation;
              const action = step.selection?.choice;
              const row = obs.measurements[0];
              const description =
                obs.phase === "hypothesis"
                  ? "消息年龄 " + obs.age_ms + " → " + obs.adjusted_ms + " ms"
                  : obs.phase === "contrast" && row
                    ? "A · 冻结 " +
                      (row.freeze_ms ?? "—") +
                      " ms / 断流 " +
                      (row.blackout_ms ?? "—") +
                      " ms"
                    : "两轮数据与环境一致性复核";
              return (
                <li key={step.observation_sha256}>
                  <small>
                    0{i + 1}　{phases[obs.phase]}
                  </small>
                  <b>{action ? decisions[action] : "决策未通过校验"}</b>
                  <span>{description}</span>
                  <small>
                    {obs.references.map((n) => sources[n - 1]).join(" + ")} ·{" "}
                    {step.elapsed_ms} ms
                  </small>
                </li>
              );
            })}
          </ol>
          <div className="line">
            <small>
              决策 {steps.length} / {spec.calls} ·{" "}
              {cloud
                ? tokens +
                  " tokens · " +
                  (unsettled ? "含未结算用量，已知及预留 " : "估算 ") +
                  money(total)
                : "无模型费用"}
            </small>
            <button onClick={() => download(job)}>
              <Download size={14} />
              导出决策记录
            </button>
          </div>
          {job.state === "needs_evidence" && (
            <p role="status">
              已停止自动执行。请按最后一条建议补采或核对证据。
            </p>
          )}
        </>
      )}
    </section>
  );
}

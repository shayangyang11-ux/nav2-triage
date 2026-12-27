import { useState } from "react";
import type { S } from "../shared/api";
import { roles, short, ms } from "../shared/labels";

export const relations = {
  initial: "首次导入",
  supplement: "同次事件补充",
  correction: "同录制更正配置",
  reproduction: "另一次复现实验",
};
export const results = {
  covered: "已覆盖",
  missing: "仍缺失",
  incomparable: "无法比较",
};
export function requestFor(d: S["Detail"]) {
  return d.workflow === "collect" ? d.case.reviews?.at(-1) : undefined;
}
export function handoffBody(
  d: S["Detail"],
  form: FormData,
  p: S["Preview"],
): S["Append"] {
  const request = requestFor(d);
  const relation = form.get("relation") as S["Append"]["relation"];
  return {
    import_id: p.import_id,
    bundle_id: p.material.bundle_id,
    source_run_id: d.selected_run_id!,
    relation,
    actor: String(form.get("actor")).trim(),
    reason: String(form.get("reason")).trim(),
    review_version: request?.version ?? null,
    items:
      request?.plan?.streams.map((_, item) => ({
        item,
        status:
          relation === "reproduction"
            ? "incomparable"
            : (form.get("status" + item) as S["Assessment"]["status"]),
        reason: String(form.get("note" + item)).trim(),
      })) ?? [],
  };
}
export function HandoffFields({ d, m }: { d: S["Detail"]; m: S["Material"] }) {
  const parent = d.case.revisions.at(-1)!;
  const differentDevice = parent.material.device_id !== m.device_id;
  const [relation, change] = useState(
    differentDevice ? "reproduction" : "supplement",
  );
  const plan = requestFor(d)?.plan;
  const trial = relation === "reproduction";
  return (
    <div className="handoff">
      <p>
        来源　V{parent.ordinal} · {short(d.selected_run_id!)}　→　V
        {parent.ordinal + 1}
      </p>
      <label>
        资料关联
        <select
          name="relation"
          value={relation}
          onChange={(e) => change(e.target.value)}
        >
          {(["supplement", "correction", "reproduction"] as const).map((k) => (
            <option
              key={k}
              value={k}
              disabled={
                (differentDevice && k !== "reproduction") ||
                (k === "correction" &&
                  parent.material.recording_sha256 !== m.recording_sha256)
              }
            >
              {relations[k]}
            </option>
          ))}
        </select>
      </label>
      {differentDevice && <p>设备标识与上一版本不同，只能登记为独立复现。</p>}
      <label>
        登记人
        <input name="actor" maxLength={240} required pattern=".*\S.*" />
      </label>
      <label>
        追加理由
        <input name="reason" maxLength={240} required pattern=".*\S.*" />
      </label>
      {plan && (
        <>
          <h2>
            补采核对 <small>{plan.streams.length} 项</small>
          </h2>
          <p>
            {plan.instruction}　参考 {ms(plan.window.start_ns)} –{" "}
            {ms(plan.window.end_ns)} ms
            {plan.include_startup ? "，含启动阶段" : ""}
          </p>
          <p>
            {trial
              ? "独立复现不能证明原事件的缺口已补齐。"
              : "按话题逐项登记。已覆盖仅表示记录存在，不能证明根因。"}
          </p>
          {plan.streams.map((s, i) => (
            <div key={i} className="assess">
              <div className="line">
                <b>{roles[s.role] || s.role}</b>
                <code>{s.topic || "未映射"}</code>
                <select
                  aria-label={"覆盖情况 " + (i + 1)}
                  name={"status" + i}
                  key={String(trial)}
                  disabled={trial}
                  required
                  defaultValue={trial ? "incomparable" : ""}
                >
                  <option value="" disabled>
                    请选择
                  </option>
                  {Object.entries(results).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
              </div>
              <input
                aria-label={"核对依据 " + (i + 1)}
                name={"note" + i}
                required
                maxLength={240}
                pattern=".*\S.*"
                placeholder="说明覆盖依据或缺口"
              />
            </div>
          ))}
        </>
      )}
    </div>
  );
}

export function Receipt({ c, r }: { c: S["Case"]; r: S["Revision"] }) {
  const h = r.handoff;
  if (!h) return null;
  const plan = c.reviews?.find((x) => x.version === h.review_version)?.plan;
  return (
    <div className="receipt">
      <div className="line">
        <b>
          {relations[r.relation]} · {h.actor}
        </b>
        <small>来源调查 {short(r.source_run_id!)}</small>
      </div>
      {plan &&
        h.items.map((i) => {
          const s = plan.streams[i.item];
          return (
            <div key={i.item} className="checkrow">
              <span className={"badge " + i.status}>{results[i.status]}</span>
              <code>{s.topic || s.role}</code>
              <span>{i.reason}</span>
            </div>
          );
        })}
    </div>
  );
}

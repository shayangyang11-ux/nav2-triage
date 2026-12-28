import { useState, useRef } from "react";
import { useQuery, useMutation } from "@tanstack/react-query";
import {
  ClipboardCheck,
  History,
  ArrowUpRight,
  FilePlus2,
  Download,
} from "lucide-react";
import { api, client, command, refresh, type S } from "../shared/api";
import { cid, date, roles, short, ms, titles, words } from "../shared/labels";
import { ErrorBox, Loading, go } from "../shared/ui";
import { ImportDialog } from "./Import";
import { requestFor } from "./Handoff";
import { FieldComparison } from "./FieldContext";

export const actions = {
  collect: "接受边界并申请补采",
  dispute: "提出异议",
  close: "按现有范围结案",
  reopen: "重开工单",
};
export function Trail({ c }: { c: S["Case"] }) {
  const entries = c.reviews || [];
  return (
    <section className="card pad stack">
      <h2>
        <History />
        复核记录 <small>{entries.length}</small>
      </h2>
      {!entries.length && (
        <p className="muted">
          尚无人工决定。提交后在这里保留原始意见和证据引用。
        </p>
      )}
      {entries
        .slice()
        .reverse()
        .map((r) => (
          <article className="audit" key={r.version}>
            <div className="line">
              <b>
                #{r.version}　{actions[r.action]}
              </b>
              <small>
                {r.actor} · {date(r.created_utc)}
              </small>
            </div>
            <p>{r.reason}</p>
            <div className="row">
              <button
                className="link"
                onClick={() => go(c.case_id, { run: r.run_id })}
              >
                V
                {
                  c.revisions.find((v) => v.revision_id === r.revision_id)
                    ?.ordinal
                }{" "}
                · {short(r.run_id)}
                <ArrowUpRight size={13} />
              </button>
              {r.evidence_ids.map((id) => (
                <button
                  key={id}
                  onClick={() => go(c.case_id, { run: r.run_id, evidence: id })}
                >
                  证据 {short(id)}
                </button>
              ))}
              {r.previous_version && <small>接续 #{r.previous_version}</small>}
            </div>
            {r.plan && (
              <details>
                <summary>补采单 · {r.plan.streams.length} 项</summary>
                <Plan plan={r.plan} />
              </details>
            )}
          </article>
        ))}
    </section>
  );
}
function downloadPlan(plan: S["CapturePlan"]) {
  const file = new Blob([JSON.stringify(plan, null, 2) + "\n"], {
    type: "application/json",
  });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(file);
  link.download = "plan-" + plan.run_id + ".json";
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 30000);
}

function Plan({ plan: p }: { plan: S["CapturePlan"] }) {
  return (
    <div className="stack plan">
      <b>{p.instruction}</b>
      <small>
        参考窗口　{ms(p.window.start_ns)} – {ms(p.window.end_ns)} ms{" "}
        {p.include_startup ? " · 包含启动阶段" : ""}
      </small>
      {p.streams.map((s, i) => (
        <div className="line" key={i}>
          <span>{roles[s.role] || s.role}</span>
          <code>
            {s.topic || "未映射"}
            {s.origin === "suggested" ? " · 建议" : ""}
          </code>
        </div>
      ))}
    </div>
  );
}

export function ReviewPanel({
  d,
  run,
  evidence,
  draft,
  busy,
  offline,
}: {
  d: S["Detail"];
  run: string;
  evidence: string;
  draft: string;
  busy: boolean;
  offline: boolean;
}) {
  const c = d.case,
    id = c.case_id,
    closed = d.workflow === "closed";
  const [version, pin] = useState(c.version);
  const [actor, name] = useState(""),
    [reason, write] = useState(() =>
      !closed && draft
        ? client.getQueryData<string>([
            "sourceDraft",
            id,
            run,
            c.version,
            draft,
          ]) || ""
        : "",
    ),
    [ref, choose] = useState(evidence);
  const [choice, select] = useState<S["Submit"]["action"] | "">("");
  const [source, append] = useState<S["Detail"]>();
  const [preview, show] = useState(false);
  const [done, saved] = useState<S["Review"]>();
  const retry = useRef({ body: "", key: "" });
  const eligible = d.completed_runs.includes(run);
  const q = useQuery({
    queryKey: ["findings", id, run, c.version],
    queryFn: () => api<S["Findings"]>("cases/" + id + "/findings/" + run),
    enabled: eligible,
  });
  const f = q.data,
    stale = version !== c.version,
    current = d.selected_run_id === run;
  const action = closed ? "reopen" : choice;
  const latest = requestFor(d);
  const approvedPlan = current && latest?.run_id === run ? latest.plan : null;
  const send = useMutation({
    mutationFn: async () => {
      const data = {
        actor: actor.trim(),
        reason: reason.trim(),
        run_id: run,
        evidence_ids: ref ? [ref] : [],
        ...(closed ? {} : { action }),
      };
      const body = JSON.stringify([version, data]);
      if (body !== retry.current.body)
        retry.current = { body, key: crypto.randomUUID() };
      return command<S["Review"]>(
        "cases/" + id + (closed ? "/reopen" : "/reviews"),
        retry.current.key,
        version,
        data,
      );
    },
    onSuccess: (r) => {
      pin(r.version);
      saved(r);
      write("");
      select("");
      show(false);
      refresh();
    },
    onError: () => {
      show(false);
      refresh();
    },
  });
  const disabled =
    offline || busy || !current || stale || send.isPending || !f || !!q.error;
  return (
    <div className="stack">
      <div className="split">
        <section className="card pad stack">
          <div className="line">
            <h2>
              <ClipboardCheck />
              调查边界
            </h2>
            <small>
              {cid(id)} · {short(run)}
            </small>
          </div>
          {q.error ? (
            <ErrorBox error={q.error} retry={q.refetch} />
          ) : !eligible ? (
            <p>完成调查后可复核。</p>
          ) : !f ? (
            <Loading />
          ) : (
            <>
              <b>
                {words[f.decision.verdict]} ·{" "}
                {titles[f.decision.reason] || f.decision.reason}
              </b>
              {f.decision.limitations.map((l) => (
                <p className="muted" key={l}>
                  {words[l] || l}
                </p>
              ))}
              {f.field_check && f.revision.material.capture?.field_context && (
                <FieldComparison
                  result={f.field_check}
                  context={f.revision.material.capture.field_context}
                  id={id}
                  run={run}
                />
              )}
              {f.plan && <Plan plan={f.plan} />}
              {approvedPlan && (
                <button
                  type="button"
                  disabled={disabled || preview}
                  onClick={() => downloadPlan(approvedPlan)}
                >
                  <Download size={16} />
                  下载补采单
                </button>
              )}
              {!closed && current && (
                <button
                  disabled={disabled || preview}
                  onClick={() => append(d)}
                >
                  <FilePlus2 size={16} />
                  {d.workflow === "collect" ? "登记补采资料" : "追加资料版本"}
                </button>
              )}
            </>
          )}
        </section>
        <section className="card pad stack">
          <div className="line">
            <h2>{closed ? "结案记录" : "人工复核"}</h2>
            <small>本机声明身份 · 非认证签名</small>
          </div>
          {done && (
            <div role="status" className="hint">
              已登记 #{done.version} · {actions[done.action]}
            </div>
          )}
          {!current && (
            <p>
              仅可查看历史记录。
              <button className="link" onClick={() => go(id)}>
                返回当前调查
              </button>
            </p>
          )}
          {busy && <p>请先完成、恢复或取消正在处理的调查。</p>}
          {stale && (
            <div className="notice" role="alert">
              工单已更新至 #{c.version}，草稿保留。请核对下方复核记录。
              {current && (
                <button
                  onClick={() => {
                    pin(c.version);
                    show(false);
                    send.reset();
                    select("");
                  }}
                >
                  已核对最新记录
                </button>
              )}
            </div>
          )}
          {(current || reason) && (
            <form
              className="stack opinion"
              onSubmit={(e) => {
                e.preventDefault();
                if (disabled) return;
                if (!preview) show(true);
                else send.mutate();
              }}
            >
              <fieldset disabled={disabled || preview}>
                <label>
                  复核人
                  <input
                    required
                    value={actor}
                    onChange={(e) => name(e.target.value)}
                    maxLength={240}
                    placeholder="姓名或工号"
                  />
                </label>
                {!closed && (
                  <label>
                    处理意见
                    <select
                      required
                      value={choice}
                      onChange={(e) => select(e.target.value as typeof choice)}
                    >
                      <option value="" disabled>
                        请选择
                      </option>
                      {f?.plan && (
                        <option value="collect">{actions.collect}</option>
                      )}
                      <option value="dispute">{actions.dispute}</option>
                      <option value="close">{actions.close}</option>
                    </select>
                  </label>
                )}
                <label>
                  依据记录
                  <select
                    value={ref}
                    required={action === "dispute"}
                    onChange={(e) => choose(e.target.value)}
                  >
                    <option value="">
                      不附引用{action === "dispute" ? "（异议必填）" : ""}
                    </option>
                    {evidence && (
                      <option value={evidence}>
                        时间轴所选 · {short(evidence)}
                      </option>
                    )}
                    {f?.anchors
                      .filter((a) => a.evidence_id !== evidence)
                      .map((a) => (
                        <option key={a.evidence_id} value={a.evidence_id}>
                          {roles[a.role] || a.role} · {ms(a.log_ns)} ms ·{" "}
                          {short(a.evidence_id)}
                        </option>
                      ))}
                  </select>
                </label>
                <label>
                  {closed ? "重开理由" : "复核理由"}
                  <input
                    required
                    value={reason}
                    onChange={(e) => write(e.target.value)}
                    maxLength={240}
                    placeholder="说明证据边界、待核查内容或结案范围"
                  />
                </label>
              </fieldset>
              {action === "close" && (
                <p>结案仅结束本次处置，原判断和未确认项会保留。</p>
              )}
              {preview && action && f && (
                <div className="notice stack">
                  <b>
                    {actions[action]} · {actor}
                  </b>
                  <span>
                    {c.title} · {cid(id)} / V{f.revision.ordinal} / {short(run)}
                  </span>
                  <span>{reason}</span>
                  {ref && <code>证据 {short(ref)}</code>}
                </div>
              )}
              {send.error && <ErrorBox error={send.error} />}
              <div className="row">
                {preview && (
                  <button
                    type="button"
                    disabled={send.isPending}
                    onClick={() => show(false)}
                  >
                    返回修改
                  </button>
                )}
                <button
                  className="primary"
                  disabled={
                    disabled ||
                    !action ||
                    !reason.trim() ||
                    !actor.trim() ||
                    !!(action === "dispute" && !ref)
                  }
                >
                  {preview ? "确认提交" : closed ? "预览重开" : "预览决定"}
                </button>
              </div>
            </form>
          )}
        </section>
      </div>
      <Trail c={c} />
      {source && (
        <ImportDialog source={source} close={() => append(undefined)} />
      )}
    </div>
  );
}

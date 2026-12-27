import { useEffect, useRef, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import {
  CheckCircle2,
  AlertTriangle,
  FileJson,
  FileBox,
  FileArchive,
  FileCog,
  UploadCloud,
  X,
  ArrowRight,
} from "lucide-react";
import { api, command, refresh, type S } from "../shared/api";
import { size } from "../shared/labels";
import { ErrorBox, KV, go } from "../shared/ui";

import { HandoffFields, handoffBody } from "./Handoff";
import { CaptureCard } from "./CaptureCard";
import { ContextForm } from "./FieldContext";

const incidentFiles = [
  ["manifest", "事件清单", ".json", FileJson, "必填"],
  ["recording", "原始录制", ".mcap", FileBox, "必填"],
  ["parameters", "参数快照", ".yaml,.yml", FileCog, "按清单选填"],
] as const;
const captureFiles = [
  ["bundle", "采集 ZIP", ".zip", FileArchive, "必填"],
  [
    "target",
    "原始设备配置",
    ".json",
    FileCog,
    "仅当包内缺少 target.json 时提供",
  ],
] as const;
function discard(id: string) {
  void api("imports/" + id, { method: "DELETE" }).catch(() => {});
}
export function ImportDialog({
  close,
  source,
}: {
  close: () => void;
  source?: S["Detail"];
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const files = useRef<HTMLFormElement>(null);
  const [preview, show] = useState<S["Preview"]>();
  const [limited, limit] = useState<S["WindowRequired"]>();
  const [editing, edit] = useState(false);
  const ticket = preview || limited;
  const [title, set] = useState("");
  const [names, change] = useState<Record<string, string>>({});
  const [archive, selectArchive] = useState(false);
  const optional = archive ? "target" : "parameters";
  const upload = useMutation({
    mutationFn: (body: FormData) => {
      if (!names[optional]) body.delete(optional);
      if (!body.get("sha256")) body.delete("sha256");
      return api<S["Preview"] | S["WindowRequired"]>("imports", {
        method: "POST",
        body,
      });
    },
    onSuccess: (p) => {
      if ("capture" in p) {
        limit(p);
        edit(true);
        set(p.capture.task_id + " · 导航停车调查");
        return;
      }
      show(p);
      set(p.material.incident_id + " · 导航停车调查");
    },
  });
  const create = useMutation({
    mutationFn: (form: FormData) =>
      source
        ? command<S["Case"]>(
            "cases/" + source.case.case_id + "/revisions",
            preview!.import_id,
            source.case.version,
            handoffBody(source, form, preview!),
          )
        : command<S["Case"]>("cases", preview!.import_id, undefined, {
            title: title.trim(),
            import_id: preview!.import_id,
            bundle_id: preview!.material.bundle_id,
          }),
    onError: () => refresh(),
    onSuccess: (c) => {
      refresh();
      close();
      go(c.case_id);
    },
  });
  const refine = useMutation({
    mutationFn: (body: S["FieldContext"]) =>
      api<S["Preview"]>("imports/" + ticket!.import_id + "/context", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    onSuccess: (p) => {
      show(p);
      limit(undefined);
      edit(false);
      create.reset();
    },
  });
  const busy = upload.isPending || create.isPending || refine.isPending;
  useEffect(() => {
    const d = dialog.current!;
    d.showModal();
    return () => d.close();
  }, []);
  function cancel() {
    if (!busy) {
      if (ticket) discard(ticket.import_id);
      close();
    }
  }
  const m = preview?.material;
  const follow = m?.capture?.follow_up;
  const wrongRun =
    !!follow &&
    (source?.workflow !== "collect" ||
      source.selected_run_id !== follow.run_id);
  const ready = archive ? names.bundle : names.manifest && names.recording;
  return (
    <dialog
      ref={dialog}
      onCancel={(e) => {
        e.preventDefault();
        cancel();
      }}
      aria-label="导入调查资料"
    >
      <header className="line">
        <h2>{source ? "追加资料版本" : "新建调查工单"}</h2>
        <button
          className="plain"
          aria-label="关闭"
          disabled={busy}
          onClick={cancel}
        >
          <X size={20} />
        </button>
      </header>
      <div className="steps">
        <strong>01　选择资料</strong>
        <span />
        <b className={ticket ? "teal" : ""}>02　预检与确认</b>
      </div>
      <form
        ref={files}
        hidden={!!ticket}
        onSubmit={(e) => {
          e.preventDefault();
          upload.mutate(new FormData(e.currentTarget));
        }}
        id="files"
      >
        <div className="importMode" role="group" aria-label="资料来源">
          {[false, true].map((zip) => (
            <button
              type="button"
              key={String(zip)}
              aria-pressed={zip === archive}
              disabled={busy}
              onClick={() => {
                if (zip === archive) return;
                selectArchive(zip);
                change({});
                upload.reset();
              }}
            >
              {zip ? <FileArchive size={16} /> : <FileJson size={16} />}
              {zip ? "采集证据包" : "事件文件"}
            </button>
          ))}
        </div>
        <p>
          {archive
            ? "选择 collector-export 导出的 ZIP，系统会核对任务和录制。"
            : "选择同一事件的文件，录制与参数文件名须和清单一致。"}
          总大小上限 1 GiB。
        </p>
        {(archive ? captureFiles : incidentFiles).map(
          ([name, label, accept, Icon, tip]) => (
            <label className="file" key={name}>
              <Icon size={22} />
              <div>
                <b>{label}</b>
                <small>{names[name] || accept + " · " + tip}</small>
              </div>
              <span>选择文件</span>
              <input
                type="file"
                aria-label={label}
                name={name}
                required={name !== optional}
                disabled={busy}
                accept={accept}
                onChange={(e) => {
                  change({ ...names, [name]: e.target.files?.[0]?.name || "" });
                  upload.reset();
                }}
              />
            </label>
          ),
        )}
        {names[optional] && (
          <button
            type="button"
            className="link"
            onClick={() => {
              (
                files.current!.elements.namedItem(optional) as HTMLInputElement
              ).value = "";
              change({ ...names, [optional]: "" });
              upload.reset();
            }}
          >
            {archive ? "移除设备配置" : "移除参数快照"}
          </button>
        )}
        {archive && (
          <label>
            整包 SHA-256 <small> · 选填</small>
            <input
              name="sha256"
              disabled={busy}
              spellCheck={false}
              autoComplete="off"
              pattern="[0-9a-f]{64}"
              title="请输入 64 位小写十六进制摘要"
              placeholder="粘贴发送方提供的 64 位小写摘要"
              onChange={() => upload.reset()}
            />
          </label>
        )}
      </form>
      {editing && (
        <ContextForm
          capture={limited?.capture || m!.capture!}
          limited={!!limited}
          busy={busy}
          submit={refine.mutate}
        />
      )}
      {m && (
        <form
          id="confirm"
          hidden={editing}
          onSubmit={(e) => {
            e.preventDefault();
            if (wrongRun || editing || busy) return;
            create.mutate(new FormData(e.currentTarget));
          }}
        >
          <div className={m.coverage === "ok" ? "hint" : "hint uncertain"}>
            {m.coverage === "ok" ? (
              <CheckCircle2 size={18} />
            ) : (
              <AlertTriangle size={18} />
            )}
            预检完成 ·{" "}
            {m.coverage === "ok"
              ? m.capture
                ? "窗口内话题覆盖齐全"
                : "覆盖完整"
              : m.coverage === "partial"
                ? "部分记录存在缺口"
                : "窗口内无数据"}
          </div>
          <CaptureCard capture={m.capture} />
          {m.capture?.recording_window && !wrongRun && (
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                edit(true);
                create.reset();
              }}
            >
              {m.capture.field_context ? "编辑事件单" : "设置时间段与运动对照"}
            </button>
          )}
          {wrongRun ? (
            <p className="error" role="alert">
              这份补采包绑定了原调查，请到对应工单的“登记补采资料”中追加。
            </p>
          ) : source ? (
            <HandoffFields d={source} m={m} />
          ) : (
            <label>
              工单标题
              <input
                autoFocus
                maxLength={240}
                required
                value={title}
                onChange={(e) => set(e.target.value)}
              />
            </label>
          )}
          <KV name="清单标识">{m.incident_id}</KV>
          <KV name="设备">{m.device_id || "未声明"}</KV>
          <KV name="资料大小">{size(m.size_bytes)}</KV>
          {!!m.warnings.length && (
            <details>
              <summary>查看 {m.warnings.length} 条预检提示</summary>
              {m.warnings.map((w) => (
                <code key={w}>{w}</code>
              ))}
            </details>
          )}
        </form>
      )}
      {(upload.error || create.error || refine.error) && (
        <ErrorBox error={upload.error || create.error || refine.error} />
      )}
      <footer className="line">
        <button
          onClick={() => {
            refine.reset();
            if (editing && preview) {
              edit(false);
              return;
            }
            if (ticket) {
              discard(ticket.import_id);
              limit(undefined);
              edit(false);
              show(undefined);
              create.reset();
            } else cancel();
          }}
          disabled={busy}
        >
          {editing && m ? "放弃编辑" : ticket ? "重新选择" : "取消"}
        </button>
        <button
          className="primary"
          form={editing ? "incident" : m ? "confirm" : "files"}
          type="submit"
          disabled={
            busy || wrongRun || (!editing && (m ? !title.trim() : !ready))
          }
        >
          {m ? <CheckCircle2 size={16} /> : <UploadCloud size={16} />}
          {busy
            ? "处理中…"
            : editing
              ? "应用并重新预检"
              : m
                ? source
                  ? "确认追加"
                  : "确认建单"
                : "上传并预检"}
          <ArrowRight size={15} />
        </button>
      </footer>
    </dialog>
  );
}

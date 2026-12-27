import { useState, useEffect, type ReactNode } from "react";
import {
  AlertCircle,
  Check,
  Copy,
  LoaderCircle,
  RefreshCcw,
} from "lucide-react";
import { stateNames } from "./labels";
export function Brand() {
  return (
    <div className="brand">
      <svg width="30" height="30" viewBox="0 0 32 32" aria-hidden>
        <path
          d="M5 26V6l22 20V6"
          stroke="currentColor"
          fill="none"
          strokeWidth="3"
          strokeLinejoin="round"
        />
        <circle cx="5" cy="26" r="4" fill="#54e3ce" />
        <circle cx="27" cy="6" r="4" fill="#54e3ce" />
      </svg>
      Nav2 <span>Triage</span>
    </div>
  );
}
export function Status({ state }: { state: string }) {
  return (
    <span className={"badge " + state}>
      <i />
      {stateNames[state] || state}
    </span>
  );
}
export function CopyButton({
  text,
  label = "复制",
  children,
}: {
  text: string;
  label?: string;
  children?: ReactNode;
}) {
  const [done, set] = useState("");
  useEffect(() => {
    if (done) {
      const t = setTimeout(() => set(""), 1700);
      return () => clearTimeout(t);
    }
  }, [done]);
  return (
    <button
      className="copy"
      title={label}
      aria-label={label}
      onClick={() =>
        navigator.clipboard.writeText(text).then(
          () => set("已复制"),
          () => set("复制失败"),
        )
      }
    >
      {done === "已复制" ? <Check size={15} /> : <Copy size={15} />}
      {done || children}
    </button>
  );
}
export function ErrorBox({
  error,
  retry,
}: {
  error: unknown;
  retry?: () => unknown;
}) {
  return (
    <div role="alert" className="error">
      <AlertCircle size={17} />
      {error instanceof Error ? error.message : String(error)}
      {retry && (
        <button onClick={() => retry()}>
          <RefreshCcw size={14} />
          重试
        </button>
      )}
    </div>
  );
}
export function Loading() {
  return (
    <div className="empty">
      <LoaderCircle className="spin" />
      正在读取工作区…
    </div>
  );
}
export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}
export function KV({ name, children }: { name: string; children: ReactNode }) {
  return (
    <div className="kv">
      <span>{name}</span>
      <div>{children}</div>
    </div>
  );
}
export function go(
  id: string,
  options: Record<string, string> = {},
  replace = false,
) {
  const params = new URLSearchParams(
    Object.entries(options).filter(([, v]) => v),
  );
  const hash = "#/cases/" + id + (params.size ? "?" + params : "");
  if (!replace) {
    location.hash = hash;
    return;
  }
  history.replaceState(null, "", hash);
  dispatchEvent(new Event("hashchange"));
}

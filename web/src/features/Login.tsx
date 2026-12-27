import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { ArrowRight, KeyRound, ShieldCheck } from "lucide-react";
import { api, client, type S } from "../shared/api";
import { Brand, ErrorBox } from "../shared/ui";
export function Login() {
  const [code, set] = useState("");
  const login = useMutation({
    mutationFn: () =>
      api<S["Ticket"]>("session", {
        method: "POST",
        headers: { Authorization: "Bearer " + code.trim() },
      }),
    onSuccess: (t) => {
      set("");
      client.setQueryData(["session"], t);
    },
  });
  return (
    <main className="login">
      <section className="hero">
        <Brand />
        <svg viewBox="0 0 640 500" className="mapart" aria-hidden>
          <defs>
            <pattern
              id="dots"
              width="20"
              height="20"
              patternUnits="userSpaceOnUse"
            >
              <circle cx="1" cy="1" r="1" fill="#7897b8" opacity=".4" />
            </pattern>
            <radialGradient id="laser">
              <stop stopColor="#34d4c1" stopOpacity=".32" />
              <stop offset="1" stopColor="#34d4c1" stopOpacity=".03" />
            </radialGradient>
          </defs>
          <rect width="640" height="500" fill="url(#dots)" />
          <g fill="#17354a" stroke="#396075" strokeWidth="2">
            {[40, 160, 280, 400, 520].map((x) => (
              <g key={x}>
                <rect x={x} y="36" width="74" height="123" rx="5" />
                <rect x={x} y="319" width="74" height="145" rx="5" />
              </g>
            ))}
          </g>
          <path
            d="M137 448V282Q137 239 180 239H446"
            fill="none"
            stroke="#47d9bf"
            strokeWidth="4"
            strokeLinecap="round"
          />
          <path
            d="M446 239H558Q618 239 618 180V71"
            fill="none"
            stroke="#95ccce"
            strokeWidth="3"
            strokeDasharray="8 9"
          />
          <circle cx="407" cy="239" r="166" fill="url(#laser)" />
          {[56, 111, 166].map((r) => (
            <circle
              key={r}
              cx="407"
              cy="239"
              r={r}
              fill="none"
              stroke="#44cbb8"
              opacity=".5"
              strokeDasharray="3 5"
            />
          ))}
          {Array.from({ length: 140 }, (_, i) => {
            const a = (i * Math.PI) / 70;
            const r =
              Math.min(162, 79 / Math.abs(Math.sin(a))) + Math.sin(i * 90) * 3;
            return (
              <circle
                key={i}
                cx={407 + Math.cos(a) * r}
                cy={239 + Math.sin(a) * r}
                r="1.8"
                fill="#58d9c7"
              />
            );
          })}
          <rect
            x="378"
            y="217"
            width="58"
            height="44"
            rx="12"
            fill="#0d2537"
            stroke="#57e9d3"
            strokeWidth="2"
          />
          <path d="M397 226L422 239 397 252 402 239Z" fill="#8ff8e4" />
          <circle cx="523" cy="239" r="18" fill="#e3a455" opacity=".28" />
          <circle cx="523" cy="239" r="6" fill="#ffc278" />
          <circle cx="137" cy="448" r="8" fill="#47d9bf" />
        </svg>
        <div className="heroCaption">
          <b>导航故障调查工作台</b>
          <p>追踪指令变化，回查每一条原始证据。</p>
        </div>
      </section>
      <section className="loginPane">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            login.mutate();
          }}
        >
          <div className="iconblock">
            <KeyRound />
          </div>
          <h1>连接本地工作区</h1>
          <p>输入启动服务时终端显示的一次性启动码。</p>
          <label>
            启动码
            <input
              autoFocus
              type="password"
              placeholder="粘贴 One-time code"
              autoComplete="off"
              value={code}
              onChange={(e) => set(e.target.value)}
            />
          </label>
          {login.error && <ErrorBox error={login.error} />}
          <button
            className="primary"
            disabled={!code.trim() || login.isPending}
          >
            进入工作台 <ArrowRight size={17} />
          </button>
          <div className="row muted">
            <ShieldCheck size={16} />
            本机连接 · 调查资料保存在本地
          </div>
        </form>
      </section>
    </main>
  );
}

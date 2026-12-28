import { useState, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { QueryClientProvider, useQuery } from "@tanstack/react-query";
import {
  Folders,
  Activity,
  Plus,
  ChevronRight,
  ShieldCheck,
} from "lucide-react";
import { api, client, type S } from "./shared/api";
import { Brand, Loading } from "./shared/ui";
import { cid } from "./shared/labels";
import { Login } from "./features/Login";
import { ImportDialog } from "./features/Import";
import { List } from "./features/List";
import { Workspace } from "./features/Workspace";
import "./style.css";
import "./review.css";

function App() {
  const [hash, setHash] = useState(location.hash);
  const [upload, setUpload] = useState(false);
  useEffect(() => {
    function change() {
      setHash(location.hash);
    }
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, []);
  const ticket = useQuery({
    queryKey: ["session"],
    queryFn: () => api<S["Ticket"]>("session"),
    staleTime: Infinity,
  });
  const health = useQuery({
    queryKey: ["health"],
    queryFn: () => api("health"),
    enabled: !!ticket.data,
    refetchInterval: 15000,
  });
  if (ticket.isPending) return <Loading />;
  if (!ticket.data) return <Login />;
  const [route, params] = hash.split("?");
  const job = route === "#/jobs";
  const id = route.match(/^#\/cases\/([a-f0-9]{32})$/)?.[1];
  return (
    <>
      <header className="bar">
        <div className="wrap line">
          <a href="#/cases">
            <Brand />
          </a>
          <nav>
            <a className={!job ? "selected" : ""} href="#/cases">
              <Folders />
              工单中心
            </a>
            <a className={job ? "selected" : ""} href="#/jobs">
              <Activity />
              运行记录
            </a>
          </nav>
          <div className="local">
            <i className={health.isError ? "offline" : ""} />
            {health.isError ? "服务断开" : "本地工作区"}
          </div>
        </div>
      </header>
      <main className="wrap">
        <div className="crumb line">
          <div className="row">
            <a href={job ? "#/jobs" : "#/cases"}>
              {job ? "运行记录" : "工单中心"}
            </a>
            {id && (
              <>
                <ChevronRight size={14} />
                <code>{cid(id)}</code>
              </>
            )}
          </div>
          <button
            className={id ? "" : "primary"}
            onClick={() => setUpload(true)}
          >
            <Plus size={16} />
            新建工单
          </button>
        </div>
        {id ? (
          <Workspace key={id} id={id} params={new URLSearchParams(params)} />
        ) : (
          <List key={route} jobs={job} upload={() => setUpload(true)} />
        )}
        <footer className="end line">
          <span className="row">
            <ShieldCheck size={15} />
            本机离线调查 · 离线脚本策略
          </span>
          <span>Nav2 Triage　0.1.0.dev64</span>
        </footer>
      </main>
      {upload && <ImportDialog close={() => setUpload(false)} />}
    </>
  );
}
createRoot(document.getElementById("root")!).render(
  <QueryClientProvider client={client}>
    <App />
  </QueryClientProvider>,
);

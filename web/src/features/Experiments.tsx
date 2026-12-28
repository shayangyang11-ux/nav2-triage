import { useQuery } from "@tanstack/react-query";
import { ChevronRight, FlaskConical, History, Plus } from "lucide-react";
import { api, type S } from "../shared/api";
import { date, short } from "../shared/labels";
import { Empty, ErrorBox, go, Loading } from "../shared/ui";
import { Flag, live } from "./experiments/presentation";
import Draft from "./experiments/Draft";
import Receipt from "./experiments/Receipt";
import "../experiments.css";

type Props = {
  id: string;
  run: string;
  selected: string | null;
  version: number;
  current: boolean;
  ready: boolean;
  offline: boolean;
};
export default function Experiments(props: Props) {
  if (!props.ready)
    return (
      <section className="card">
        <Empty>
          <FlaskConical size={28} />
          <h2>等待已完成的调查</h2>
          <p>调查完成后，可用已核验的扫描记录创建实验。</p>
        </Empty>
      </section>
    );
  return <Desk {...props} />;
}
function Desk({ id, run, version, selected, current, offline }: Props) {
  const path = "cases/" + id + "/runs/" + run + "/experiments";
  const history = useQuery({
    queryKey: ["experiment-history", path],
    queryFn: () => api<S["ExperimentHistory"]>(path),
    staleTime: 0,
    refetchInterval: (q) => (q.state.data?.experiments.some(live) ? 650 : 6000),
  });
  const jobs = history.data?.experiments || [];
  const open = (experiment: string) =>
    go(id, { view: "experiments", run, experiment });
  const pick =
    selected && /^[a-f0-9]{32}$/.test(selected)
      ? selected
      : selected === "new"
        ? ""
        : jobs[0]?.experiment_id || "";
  if (!history.data)
    return history.error ? (
      <ErrorBox error={history.error} retry={history.refetch} />
    ) : (
      <Loading />
    );
  return (
    <div className="xp">
      <aside className="card">
        <div className="line">
          <h2>
            <History />
            实验记录
          </h2>
          <button disabled={!current || !pick} onClick={() => open("new")}>
            <Plus size={15} />
            新建实验
          </button>
        </div>
        <small>调查 {short(run)} · 最近 20 次及全部未结束任务</small>
        {history.error && (
          <ErrorBox error={history.error} retry={history.refetch} />
        )}
        <div className="xp-list">
          {!pick && current && (
            <div className="xp-draft">
              <FlaskConical size={16} />
              扫描时效建议 <ChevronRight size={16} />
            </div>
          )}
          {jobs.map((j) => (
            <button
              key={j.experiment_id}
              aria-pressed={pick === j.experiment_id}
              onClick={() => open(j.experiment_id)}
            >
              <span className="line">
                <code>{short(j.experiment_id)}</code>
                <Flag job={j} />
              </span>
              <small>
                {date(j.events[0].utc)} · {j.plan.request.tick_ms} ms
              </small>
            </button>
          ))}
        </div>
      </aside>
      {pick ? (
        <Receipt
          key={path + "/" + pick}
          identity={pick}
          path={path}
          offline={offline || !!history.error}
          version={version}
        />
      ) : current ? (
        <Draft
          key={path + "/" + version}
          version={version}
          path={path}
          offline={offline || !!history.error}
          open={open}
        />
      ) : (
        <section className="card">
          <Empty>
            当前调查仅可回查历史记录。请在最新资料的调查完成后创建实验。
          </Empty>
        </section>
      )}
    </div>
  );
}

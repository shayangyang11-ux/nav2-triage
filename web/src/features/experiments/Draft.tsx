import { useRef, useState } from "react";
import { useQuery, useMutation } from "@tanstack/react-query";
import { Check, FlaskConical } from "lucide-react";
import { api, client, command, type S } from "../../shared/api";
import { ErrorBox, Loading } from "../../shared/ui";
import { Guard, Metrics, ms, type Job } from "./presentation";

type Tick = S["Approval"]["tick_ms"];

export default function Draft({
  path,
  version,
  offline,
  open,
}: {
  path: string;
  version: number;
  offline: boolean;
  open: (id: string) => void;
}) {
  const [tick, setTick] = useState<Tick>(10);
  const token = useRef({ digest: "", key: "" });
  const preview = useQuery({
    queryKey: ["experiment-preview", path, version, tick],
    queryFn: () =>
      api<S["Proposal"]>(
        path + "/preview?version=" + version + "&tick_ms=" + tick,
      ),
    staleTime: 0,
  });
  const proposal = preview.data,
    plan = proposal?.plan;
  const approve = useMutation({
    mutationFn: (digest: string) => {
      if (token.current.digest !== digest)
        token.current = { digest, key: crypto.randomUUID() };
      return command<Job>(path, token.current.key, version, {
        tick_ms: tick,
        plan_sha256: digest,
      } satisfies S["Approval"]);
    },
    onSuccess: (job) => {
      void client.invalidateQueries({ queryKey: ["experiment-history", path] });
      open(job.experiment_id);
    },
    onError: () => {
      void preview.refetch();
      void client.invalidateQueries({ queryKey: ["detail"] });
    },
  });
  return (
    <section className="card xp-body">
      <div className="line">
        <h2>
          <FlaskConical />
          扫描消息时效检查
        </h2>
        <span className="xp-flag">待核对</span>
      </div>
      <p className="xp-intro">
        消息时间戳过旧时，录制端还在收到扫描吗？用这次调查的扫描记录和超时设置，逐点比较消息年龄与到达间隔。
      </p>
      <div className="row xp-ticks">
        <b>检查步长</b>
        <div className="row">
          {([10, 20, 50] as const).map((t) => (
            <button
              key={t}
              aria-pressed={tick === t}
              disabled={approve.isPending}
              onClick={() => {
                setTick(t);
                approve.reset();
              }}
            >
              {t} ms
            </button>
          ))}
        </div>
        <small>步长越短，检查点越密</small>
      </div>
      {preview.error ? (
        <ErrorBox error={preview.error} retry={preview.refetch} />
      ) : !plan || !proposal ? (
        <Loading />
      ) : (
        <>
          <Metrics
            items={[
              ["扫描记录", plan.scan_count + " 条"],
              [
                "检查点",
                proposal.review.results.preview_scan_freshness.facts.find(
                  (f) => f.name === "ticks",
                )?.value || "—",
              ],
              ["超时阈值", ms(plan.timeout_ns) + " ms"],
              [
                "事件窗口",
                (
                  Number(
                    BigInt(plan.window.end_ns) - BigInt(plan.window.start_ns),
                  ) / 1e9
                ).toFixed(3) + " s",
              ],
            ]}
          />
          <p className="xp-note">
            {plan.anchor
              ? "本计划将按原调查的监控事件时刻复核重复时间戳假设，保留事件和扫描的证据引用。"
              : "原调查缺少适用的监控事件。仍可复核窗口时序，事件假设将标记为证据不足。"}
          </p>
          <Guard
            plan={plan}
            digest={proposal.review.plan_sha256}
            review={proposal.review}
          />
          <div className="xp-foot line">
            <span>批准后冻结输入与环境。启动前仍可取消。</span>
            <button
              className="primary"
              disabled={offline || approve.isPending || preview.isFetching}
              onClick={() => approve.mutate(proposal.review.plan_sha256)}
            >
              <Check size={16} />
              {approve.isPending ? "正在入队…" : "批准并入队"}
            </button>
          </div>
        </>
      )}
      {approve.error && <ErrorBox error={approve.error} />}
    </section>
  );
}

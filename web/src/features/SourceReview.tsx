import {
  GitBranch,
  ArrowUpRight,
  FileSearch,
  ChevronRight,
  ShieldAlert,
} from "lucide-react";
import { client, type S } from "../shared/api";
import { CopyButton, go } from "../shared/ui";
import { ms, short } from "../shared/labels";
import "../source-review.css";

type Result = S["SourceResult"];
const next: Record<Result["next_check"], [string, string]> = {
  confirm_deployment: [
    "部署声明冲突",
    "补采事件时段的部署提交、软件版本与节点参数。确认版本后重新调查，暂缓源码归因。",
  ],
  pair_input_output: [
    "发现时间戳复用候选",
    "同步采集发布节点输入与输出，按同帧配对核对采集戳。核实驱动时钟和 TF，再判断首次改写位置。",
  ],
  inspect_upstream: [
    "所选路径透传时间戳",
    "检查上游驱动和采集时钟。需要同帧输入输出证明运行路径。",
  ],
  check_protection: [
    "保护配置待核对",
    "核对现场超时阈值和监控区域。放宽阈值可能掩盖已有延迟。",
  ],
  collect_evidence: [
    "事件证据不足",
    "补采停车前的扫描历史、监控状态和运行参数，核对同一时钟。",
  ],
  resolve_source: [
    "静态路径未闭合",
    "核对话题重映射、实际发布者与允许读取的模块范围。",
  ],
  no_change: ["未发现需要改写的证据", "保留保护参数，复核停车边界和现有证据。"],
};
const match = { unknown: "未知", consistent: "一致", conflict: "冲突" };
const timing = {
  incomparable: "时钟不可比",
  within: "窗口内",
  overlap: "部分重合",
  before: "窗口前",
  after: "窗口后",
};
const tools: Record<string, string> = {
  check_stamp_event: "事件校验",
  find_scan_publisher: "查找发布者",
  trace_stamp_assignment: "追踪赋值",
};
const references = [
  ["原地旋转的速度比较", "017de6c22471a77bd366817493597a37963a3c85"],
  ["点数达到检测阈值", "bd47a9415537c273be75c5fe7b105e59c354c429"],
  ["点云高度坐标系", "3fc1600c51469a1d9659f1fa29815fdad6084b8a"],
];

function note(r: Result) {
  const e = r.event;
  const loc = r.site
    ? r.site.file.path + " L" + r.site.stamp_line
    : r.path.at(-1)?.file;
  return [
    e && "帧龄 " + ms(e.age_ns) + " ms / 超时 " + ms(e.timeout_ns) + " ms",
    next[r.next_check][0],
    loc && "静态线索 " + loc,
    "待查提交 " + short(r.commit),
    r.observed_commit && "读回 " + short(r.observed_commit),
    next[r.next_check][1],
  ]
    .filter(Boolean)
    .join("。")
    .slice(0, 240);
}

export function SourceReview({
  id,
  run,
  version,
  review,
  compare,
  select,
  disabled,
}: {
  id: string;
  run: string;
  version: number;
  review: S["SourceReview"];
  compare: boolean;
  select: (mode: boolean) => void;
  disabled: boolean;
}) {
  const other = compare && review.comparison;
  const r = other || review.primary;
  const e = r.event;
  const blocked = r.next_check === "confirm_deployment";
  const [title, advice] = next[r.next_check];
  const draft = note(r);
  const jump = (evidence: string) => go(id, { run, evidence });
  return (
    <section className={"card pad sr-panel" + (blocked ? " sr-block" : "")}>
      <div className="line">
        <h2>
          <FileSearch />
          源码调查 <small>只读 · 本地分析</small>
        </h2>
        {review.comparison && (
          <div className="sr-switch" role="group" aria-label="读回对照">
            <button aria-pressed={!other} onClick={() => select(false)}>
              工单证据
            </button>
            <button aria-pressed={!!other} onClick={() => select(true)}>
              加入冲突读回
            </button>
          </div>
        )}
      </div>
      <div className="sr-band">
        <div>
          <small>01　录制事件</small>
          {e ? (
            <>
              <strong>
                {ms(e.age_ns)} ms <span> / 阈值 {ms(e.timeout_ns)} ms</span>
              </strong>
              <p>
                同戳 {e.same_stamp_count} 帧 · 末帧距事件 {ms(e.arrival_gap_ns)}{" "}
                ms
              </p>
              <button className="link" onClick={() => jump(e.monitor_id)}>
                回查监控证据 <ArrowUpRight size={14} />
              </button>
            </>
          ) : (
            <strong>未绑定过期帧</strong>
          )}
        </div>
        <div>
          <small>02　部署核对</small>
          <strong>
            {r.sample_sha256
              ? "提交" +
                match[r.commit_match] +
                " · 版本" +
                match[r.version_match]
              : "缺少部署读回"}
          </strong>
          <p>
            Git <code>{short(r.commit)}</code>　读回{" "}
            <code>{r.observed_commit ? short(r.observed_commit) : "—"}</code>
          </p>
          <small>
            {r.timing
              ? timing[r.timing] + " · " + r.drift.length + " 项参数差异"
              : "仅核对所选源码，运行版本待确认"}
          </small>
        </div>
        <div>
          <small>03　发布路径</small>
          <strong>{title}</strong>
          {r.site ? (
            <>
              <code>
                {r.site.file.path} · L{r.site.stamp_line}
              </code>
              <p>
                {r.site.symbol} → {r.site.topic}
              </p>
            </>
          ) : blocked ? (
            <p>停止追踪，未读取发布端源码。</p>
          ) : r.path.length ? (
            r.path.map((h) => (
              <p key={h.module}>
                <code>
                  {h.file}
                  {h.line ? " · L" + h.line : ""}
                </code>
              </p>
            ))
          ) : (
            <p>暂无可用的赋值位置。</p>
          )}
        </div>
      </div>
      <div className="sr-next">
        {blocked ? <ShieldAlert size={19} /> : <GitBranch size={19} />}
        <div>
          <b>{other ? "演示对照 · 未更改原工单" : "待核实"}</b>
          <p>{advice}</p>
        </div>
        {other ? (
          <button onClick={() => select(false)}>返回工单证据</button>
        ) : (
          r.next_check !== "no_change" && (
            <button
              disabled={disabled}
              onClick={() => {
                const token = crypto.randomUUID();
                client.setQueryData(
                  ["sourceDraft", id, run, version, token],
                  draft,
                );
                go(id, {
                  view: "review",
                  run,
                  evidence: e?.monitor_id || "",
                  draft: token,
                });
              }}
            >
              带入人工复核 <ChevronRight size={14} />
            </button>
          )
        )}
      </div>
      <details>
        <summary>核对帧戳、来源与调查记录</summary>
        {e && (
          <div className="sr-frames">
            {e.frames.map((f) => (
              <button key={f.evidence_id} onClick={() => jump(f.evidence_id)}>
                <small>帧 #{f.ordinal} ↗</small>
                <span>到达 {ms(f.arrival_ns)} ms</span>
                <span>采集 {ms(f.header_ns)} ms</span>
              </button>
            ))}
          </div>
        )}
        {e?.modeled_age_ns && (
          <p>
            事件复算 · 如果重复帧的采集戳按到达间隔推进，模型帧龄为{" "}
            {ms(e.modeled_age_ns)} ms。该数值未经实测。
          </p>
        )}
        <p>
          本地规划器　
          {r.tools.map((k) => tools[k] || k).join(" → ") || "未进入源码规划"}
        </p>
        <p>
          启动文件　{r.launch} · {r.node}
        </p>
        {r.drift.length > 0 && <p>差异字段　{r.drift.join(" · ")}</p>}
        <div className="row">
          {Object.entries({
            输入: r.input_sha256,
            录制: r.recording_sha256,
            Git: r.commit,
            启动文件: r.launch_sha256,
            读回: r.sample_sha256,
            发布端: r.site?.file.sha256,
          }).map(
            ([name, value]) =>
              value && (
                <CopyButton
                  key={name}
                  text={value}
                  label={"复制" + name + "摘要"}
                >
                  {name} {short(value)}
                </CopyButton>
              ),
          )}
          <CopyButton
            text={JSON.stringify(
              { case_id: id, run, version, comparison: !!other, source: r },
              null,
              2,
            )}
            label="复制源码复核记录"
          >
            复制复核记录
          </CopyButton>
        </div>
      </details>
      <details>
        <summary>Nav2 上游历史修复 · 独立参考</summary>
        <p>
          以下三个公开案例未与本工单的部署版本或录制绑定，不参与归因、补丁或回归判定。链接将打开
          GitHub。
        </p>
        <div className="row">
          {references.map(([name, sha]) => (
            <a
              key={sha}
              href={
                "https://github.com/ros-navigation/navigation2/commit/" + sha
              }
              target="_blank"
              rel="noreferrer"
            >
              {name} ↗
            </a>
          ))}
        </div>
      </details>
    </section>
  );
}

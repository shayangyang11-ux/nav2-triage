import { QueryClient, useQuery } from "@tanstack/react-query";
import type { components, paths } from "./api.d";
export type S = components["schemas"] & {
  Decision: components["schemas"]["Findings"]["decision"];
  Comparison: paths["/api/v1/cases/{case_id}/compare"]["get"]["responses"][200]["content"]["application/json"];
};
export const client = new QueryClient({
  defaultOptions: {
    queries: { retry: false, staleTime: 5000, refetchOnWindowFocus: false },
  },
});
const messages: Record<string, string> = {
  readback_binding: "读回快照绑定了不同的工单输入，请核对录制和配置摘要。",
  device_mismatch: "读回快照与工单设备不一致，请核对设备身份。",
  node_mismatch: "读回节点与登记的监控节点不一致。",
  clock_mismatch: "当前录制不支持与读回快照共用系统时钟。",
  source_selection: "请核对已登记的发布模块与源码文件范围。",
  patch_changed: "审核状态已变化。请刷新后核对最新决定。",
  patch_identity: "预览与当前调查证据不一致，已停止审核。",
  patch_integrity: "补丁文件未通过校验。请保留原件并核对来源。",
  patch_clock: "批准隔离试验需要核实采集时钟。合成示例不能批准。",
  patch_transition: "此决定已失效，请刷新后核对最新状态。",
  patch_binding: "固定提交中的启动配置或源码与预览不一致。",
  missing_binding: "该调查缺少监控参数快照或节点绑定，暂不能生成补丁。",
  git_read: "请核对服务端已登记的本地 Git 项目和版本。",
  invalid_repository: "登记的仓库目录不可用，请核对本地路径和磁盘挂载。",
  missing_git: "工作台未找到 Git，请检查安装和服务进程的环境变量。",
  engineering_disabled: "工作台未登记工程配置。",
  invalid_decision: "模型选择或证据引用未通过校验，已停止执行。",
  planner_error: "规划器未返回有效结果，已停止执行。",
  decision_unsettled: "服务中断，无法确认上次模型请求是否已计费，未自动重试。",
  request_unsettled: "模型请求缺少结算记录，调查已停止。请先核对服务商用量，系统不会自动重发。",
  provider_timeout: "模型请求超时，未重试。",
  provider_protocol: "模型响应或用量记录未通过校验。",
  provider_auth: "请核对本机模型凭据。",
  provider_quota: "模型调用预算或配额不足。",
  provider_busy: "模型服务繁忙，未重试。",
  provider_unavailable: "模型服务暂时不可用。",
  provider_rejected: "模型服务拒绝请求。",
  stale_experiment: "实验状态已变化，请查看最新记录再操作。",
  plan_changed: "计划摘要与当前输入或环境不符，请重新核对计划。",
  unverified_timeout: "缺少有效的观测源超时阈值。请核对事件单或参数快照。",
  unverified_scan:
    "扫描通道、帧或消息时钟未核实。请检查采集资料和时间对齐声明。",
  invalid_timeline: "请核对事件开始前的扫描历史、记录顺序及时间步长。",
  experiment_budget: "扫描超过 4096 条，请缩小事件窗口。",
  not_latest_run: "仅最新资料的最后一次调查可创建实验。",
  unknown_experiment: "找不到该实验，请核对工单和调查编号。",
  unknown_link: "该调查未关联到此工单，请重新选择调查。",
  missing_result: "尚无已核验的实验结果。",
  incomplete_run: "请先完成本次调查。",
  resume_required: "上次执行已中断，请选择恢复实验。",
  not_interrupted: "此实验尚未执行，请选择启动实验。",
  missing_database: "未找到本地实验台账。",
  corrupt_experiment: "实验数据校验失败，请从备份恢复台账。",
  queue_full: "未结束的实验已达上限，请处理已有任务。",
  recovery_required: "请先核对上次执行的状态。",
  worker_error: "计算进程异常退出，请检查本地执行环境。",
  owner_lost: "上次执行进程已退出，未发布结果。",
  operator_interrupt: "操作员中断了上次执行。",
  engine_changed: "执行环境已变化，请重新预览并批准计划。",
  sandbox_unavailable: "执行环境不可用，请检查本地限额支持。",
  resource_limit: "计算资源已达上限。",
  invalid_output: "计算结果未通过独立核验。",
  deadline: "执行超过墙钟时间限制。",
  attempt_limit: "已用完两次执行机会，请取消并重新提交。",
  window_limit: "调查样本超过 10,000 条，请缩小事件时间段或前置历史。",
  context_mismatch: "事件单与采集包不匹配，请核对整包摘要。",
  window_outside_capture: "事件窗口和前置历史须位于录制区间内。",
  empty_window: "所选时间段缺少可用记录，请调整起止时间。",
  goal_unmapped: "采集任务缺少导航状态通道，无法指定目标 UUID。",
  observation_unmapped: "采集任务缺少观测通道，请取消观测时钟声明。",
  missing_target: "包内缺少设备配置，请同时选择编制任务时的 target.json。",
  duplicate_target: "包内已有设备配置，请移除另选的配置文件。",
  mixed_import: "请单独上传采集证据包，或选择事件清单和录制文件。",
  invalid_bundle: "证据包格式无效，请使用 collector-export 导出的原始 ZIP。",
  bundle_members: "证据包内的文件不符合采集或恢复要求。",
  bundle_mismatch: "证据包索引与内容不一致，请重新取得原包。",
  recording_mismatch: "录制与证据包记录不一致。",
  assignment_mismatch: "采集状态与任务不匹配。",
  missing_quality: "证据包缺少声明的质量报告。",
  quality_mismatch: "质量报告与本次采集不匹配。",
  recovery_mismatch: "恢复回执与任务或录制不匹配。",
  target_mismatch: "设备配置与任务不匹配，请核对原始 target.json。",
  bundle_digest: "整包 SHA-256 与提供的摘要不符，请向发送方核对。",
  capture_unsealed: "采集尚未封存，请先完成采集或恢复中断录制。",
  follow_up_mismatch: "补采任务与当前复核计划不一致，请核对原调查和最新计划。",
  plan_mismatch: "补采通道与原计划的角色或话题不符。",
  unresolved_stream: "原计划包含未映射的通道，请核对原始调查。",
  disk_full: "工作区空间不足，请为原包和录制副本预留空间。",
  tool_limit:
    "工具执行次数已用完，重派也占用预算。本次调查已结束，可重新调查。",
  worker_lost:
    "上次服务在调查中退出。恢复会沿用原预算，未收到回执的检查会重新执行。",
  checkpoint_failed: "检查点未写入。请核对剩余磁盘空间和目录权限，再恢复调查。",
  unavailable: "调查服务暂时不可用，请检查工作台终端后重试。",
  storage_error: "无法读取工作区，请检查数据库、权限和剩余空间。",
  case_closed: "工单已结案，请先记录重开理由。",
  not_closed: "工单状态已变更，请重新核对。",
  historical_revision: "该调查已归档，仅可查看。",
  invalid_review: "请核对复核人、理由、证据和补采计划。",
  invalid_pair: "请选择同一工单中两次不同的已完成调查。",
  invalid_revision: "请核对设备、资料关联类型和每个补采项。",
  evidence_not_found: "无法在本次调查中核验证据，请重新定位。",
  duplicate_material: "此工单已收录相同的资料包。",
  unverified_coverage: "标记为已覆盖的话题缺少匹配记录，请核对清单与录制。",
  invalid_code: "启动码不正确或已使用，请检查服务终端。",
  unauthorized: "会话已失效，请重新连接。",
  stale_case: "工单已更新，请刷新资料后重试。",
  case_busy: "本工单还有未结束的调查，请先恢复或取消。",
  busy: "工作区正在写入，请稍后重试。",
  filename_mismatch: "文件名与清单中的引用不一致，请核对录制及参数文件。",
  invalid_size: "文件为空，或清单、参数大小超限。",
  parameters_mismatch: "参数文件与清单声明不符。",
  invalid_manifest: "清单格式无效，请核对 JSON 和必填字段。",
  invalid_path: "清单只能引用同一资料目录中的文件。",
  invalid_mcap: "无法解析 MCAP 录制。",
  unknown_import: "预检已过期或已被另一次上传替换，请重新选择资料。",
  unknown_case: "工单不存在。",
  unknown_run: "工单中没有关联这次调查。",
  corrupt_material:
    "托管文件缺失或摘要已变化。请从匹配的 .assets 备份恢复原件，再重试。",
  body_limit: "上传资料总量不能超过 1 GiB。",
  snapshot_changed: "资料与已保存的输入摘要不一致。",
  invalid_request: "请求参数无效，请核对输入。",
  key_conflict: "本次请求已使用，请刷新工单。",
};
export function message(code: string) {
  return messages[code] || code;
}
export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const ticket = client.getQueryData<S["Ticket"]>(["session"]);
  if (ticket && init.method) headers.set("X-CSRF-Token", ticket.csrf_token);
  let r: Response;
  try {
    r = await fetch("/api/v1/" + path, { ...init, headers });
  } catch {
    throw new Error("无法连接本机服务，请确认工作台仍在运行。");
  }
  if (!r.ok) {
    if (r.status === 401 && path !== "session") {
      client.clear();
      window.location.reload();
    }
    const err = await r.json().catch(() => ({}));
    throw new Error(
      message(err.code || "HTTP " + r.status) +
        (err.request_id ? " · " + err.request_id.slice(0, 8) : ""),
    );
  }
  return r.json();
}
export function command<T>(
  path: string,
  key: string,
  version?: number,
  body?: unknown,
) {
  const headers: Record<string, string> = { "Idempotency-Key": key };
  if (version) headers["If-Match"] = '"' + version + '"';
  if (body) headers["Content-Type"] = "application/json";
  return api<T>(path, {
    method: "POST",
    headers,
    body: body ? JSON.stringify(body) : undefined,
  });
}
export const active = (j?: S["Job"] | null) =>
  !!j && ["queued", "preflight", "running"].includes(j.status);
export function useJobs() {
  return useQuery({
    queryKey: ["jobs"],
    queryFn: () => api<S["JobList"]>("jobs?limit=200"),
    refetchInterval: (q) => (q.state.data?.jobs.some(active) ? 1200 : 10000),
  });
}
export function useCases() {
  return useQuery({
    queryKey: ["cases"],
    queryFn: () => api<S["CaseList"]>("cases?limit=200"),
    refetchInterval: 10000,
  });
}
export function refresh() {
  for (const k of ["cases", "detail", "jobs", "snapshot"])
    void client.invalidateQueries({ queryKey: [k] });
}

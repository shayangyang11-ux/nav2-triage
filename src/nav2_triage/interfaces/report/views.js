const toolNames = {
  inspect_recording: "录制与通道覆盖",
  inspect_clock: "时钟可比性",
  trace_velocity_chain: "速度链定位",
  inspect_navigation: "导航目标状态",
  inspect_observation: "传感器与监测器",
  inspect_tf_log: "关联变换错误日志",
  inspect_tf_chain: "重建时序变换链",
  inspect_scan_history: "核查扫描到达与时间戳",
};
function deviceIssue(code) {
  const [reason, detail] = code.split(":");
  const names = new Map([
    ["navigation", "导航目标"],
    ["obstacle_detection", "障碍检测"],
    ["lidar", "激光扫描"],
    ["monitor", "监测器状态"],
    ["observation", "扫描数据"],
    ["rosout", "节点日志"],
  ]);
  const label = names.get(detail) ?? detail;
  switch (reason) {
    case "missing_capability":
      return "未声明" + label + "能力";
    case "missing_evidence":
      return "没有可解码的" + label + "记录";
    case "unknown_plugin":
      return "未安装插件 " + detail;
    case "unknown_adapter":
      return "未安装适配器 " + detail;
    default:
      return code;
  }
}
function info() {
  const items = node(
    "div",
    "metadata",
    pair("运行 ID", snap.run_id),
    pair("录制 SHA-256", snap.recording_sha256),
    pair("输入 SHA-256", snap.input_sha256),
    pair("事件窗口 [开始, 结束) ns", snap.window.start_ns + " – " + snap.window.end_ns),
    pair("历史起点 (ns)", snap.history_start_ns),
    pair("预检状态", snap.status),
    pair("判断代码", decision?.reason),
    pair("时钟限制", snap.clock.blockers.join(", ") || "无"),
    pair("预检提示", snap.warnings.join(", ") || "无"),
  );
  if (doc.plan) {
    const plan = doc.plan;
    items.append(
      pair("设备", plan.device_id + " · " + plan.kind),
      pair("可用检查", plan.enabled_tools.map((t) => toolNames[t] ?? t).join("、")),
      pair(
        "未启用检查",
        plan.excluded_tools
          .map((t) => (toolNames[t.name] ?? t.name) + " · " + t.reasons.map(deviceIssue).join("，"))
          .join(" / ") || "无",
      ),
      pair("接入提示", plan.issues.map(deviceIssue).join("，") || "无"),
    );
  }
  dialog(
    "报告详情",
    items,
    node("h3", "", "规则与事发配置"),
    pretty({ rules, deployment: snap.deployment }),
    node("h3", "", "通道映射与时钟检查"),
    pretty({ bindings: snap.bindings, clock: snap.clock }),
  );
}
function drawTable() {
  const query = $("query").value.trim().toLowerCase();
  const role = $("role").value,
    phase = $("phase").value;
  const group = groups.get($("finding").value);
  const items = records.filter(
    (e) =>
      (!role || e.role === role) &&
      (!phase || e.phase === phase) &&
      (!group || group.ids.has(e.evidence_id)) &&
      (!$("cited").checked || cited.has(e.evidence_id)) &&
      (!query ||
        [
          e.role,
          roles[e.role][0],
          e.topic,
          e.evidence_id,
          summary(e),
          JSON.stringify(e.sample),
        ].some((v) => v.toLowerCase().includes(query))),
  );
  const per = 12,
    pages = Math.max(1, Math.ceil(items.length / per));
  $("matches").textContent = "物理顺序 · " + items.length + " / " + records.length + " 条";
  $("rows").replaceChildren();
  for (const e of items.slice(state.page * per, (state.page + 1) * per)) {
    const row = node(
      "tr",
      "",
      node("td", "mono", e.sample.log_ns),
      node("td", "", roles[e.role][0]),
      node("td", "mono", e.topic),
      node("td", "mono", "#" + e.sample.ordinal),
      node("td", "", summary(e)),
      node(
        "td",
        "",
        button("定位", () => selectRecord(e, true), "link", "focus"),
      ),
    );
    if (e === state.selected) row.className = "selected";
    $("rows").append(row);
  }
  if (!items.length) {
    const td = node("td", "empty", "没有符合筛选条件的记录");
    td.colSpan = 6;
    $("rows").append(node("tr", "", td));
  }
  const prev = button("上一页", () => {
    state.page--;
    drawTable();
  });
  const next = button("下一页", () => {
    state.page++;
    drawTable();
  });
  prev.disabled = state.page === 0;
  next.disabled = state.page >= pages - 1;
  $("pages").replaceChildren(prev, node("span", "mono", state.page + 1 + " / " + pages), next);
}
function agentView() {
  const { metrics: m, limits: l } = trace;
  const header = node(
    "section",
    "card",
    node(
      "div",
      "heading",
      heading("执行概览", "pulse"),
      button("预算与配置", () =>
        dialog("运行预算与配置", pretty({ limits: l, metrics: m, tools: trace.tools })),
      ),
    ),
    node(
      "div",
      "record",
      pair("策略", trace.model_id),
      pair("步骤", m.steps + " / " + l.steps),
      pair("工具执行", m.executions + " / " + l.tools),
      pair("总耗时", m.elapsed_ms + " ms"),
      pair("终态", trace.status + " · " + trace.reason),
    ),
  );
  if (doc.cloud) {
    const profile = doc.cloud.disclosure.profile;
    const used = m.usage;
    header.append(
      node(
        "div",
        "record",
        pair("云端供应商", profile.provider),
        pair("请求模型", profile.model),
        pair("输入 / 输出 tokens", used.input_tokens + " / " + used.output_tokens),
        pair("已知用量估价 (CNY)", ((used.cost_microcny ?? 0) / 1000000).toFixed(6)),
        pair("用量核算", m.usage_known ? "按未命中高档价估算" : "不完整 · 请核对账单"),
      ),
    );
    header.append(
      node(
        "div",
        "links",
        button("外发字段与计价", () => dialog("云端调用信息", pretty(doc.cloud)), "link", "file"),
      ),
    );
  }
  const steps = node(
    "section",
    "card",
    node(
      "div",
      "heading",
      heading("工具回执", "branch"),
      node("span", "", trace.receipts.length + " 张回执"),
    ),
  );
  for (const r of trace.receipts) {
    const result = r.result;
    const detail = node("details", "receipt");
    detail.id = r.call_id;
    detail.append(
      node(
        "summary",
        "",
        node("b", "", "步骤 " + r.call_id.split(":")[1] + "　" + (toolNames[r.tool] ?? r.tool)),
        node("span", "mono", result.status + " · " + r.elapsed_ms + " ms"),
      ),
    );
    const facts = node("div", "facts");
    for (const f of result.facts) facts.append(pair(f.name, f.value));
    if (result.quality_flags.length) facts.append(pair("提示", result.quality_flags.join(", ")));
    const links = node("div", "links", node("span", "", "证据定位"));
    for (const id of result.evidence_ids) links.append(recordLink(byId.get(id)));
    links.append(button("查看回执", () => dialog(r.tool, pretty(r)), "link", "code"));
    detail.append(facts, links);
    steps.append(detail);
  }
  if (trace.receipts.length) steps.lastChild.open = true;
  else steps.append(node("p", "empty", "本次运行没有工具回执"));
  const outcome = node(
    "div",
    "outcome",
    node("b", "", decision ? "本地校验通过" : "未发布判断"),
    node("p", "mono", decision?.reason ?? trace.reason),
  );
  if (decision) outcome.append(button("查看判断依据", showProof, "link", "branch"));
  steps.append(outcome);
  const log = node(
    "section",
    "card journal",
    node(
      "div",
      "heading",
      heading("事件日志", "path"),
      node("span", "", trace.events.length + " 条"),
    ),
  );
  for (const e of trace.events) {
    const item = button("", () => dialog("事件 #" + e.seq, pretty(e)), "log");
    item.append(
      node("span", "mono", String(e.seq).padStart(2, "0")),
      node("b", "", e.kind),
      node("span", "mono", e.code || e.tool || ""),
      node("span", "mono", e.elapsed_ms + " ms"),
    );
    log.append(item);
  }
  $("agent").append(header);
  showRuntime($("agent"));
  $("agent").append(node("div", "split", steps, log));
}
function download() {
  downloadJson($("report-data").textContent, "report");
}
function downloadJson(content, kind) {
  const a = document.createElement("a");
  const file = new Blob([content], { type: "application/json" });
  a.href = URL.createObjectURL(file);
  a.download = "nav2-" + snap.incident_id + "-" + snap.run_id + "." + kind + ".json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}

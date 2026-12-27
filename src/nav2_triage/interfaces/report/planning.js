// Render only the advice actually sent at this step. Later evidence stays out of its state.
function showPlanning() {
  const requests = trace.events.filter(
    (e) => e.kind === "request" && e.attempt === 1 && e.guidance,
  );
  if (!requests.length || !decision) return;
  const panel = $("planning");
  panel.hidden = false;
  const list = node("div", "plan-steps"),
    detail = node("div", "plan-detail");
  const names = {
    scan_timeout: "扫描过期",
    scan_delivery: "到达或时间戳异常",
    tf_lookup: "坐标变换失败",
  };
  const statuses = {
    unresolved: "待核实",
    lead: "有线索",
    supported: "有证据支持",
    counterevidence: "存在反证",
  };
  const signals = {
    not_checked: "尚未检查",
    fresh: "扫描新鲜",
    stale: "扫描已过期",
    missing: "事件前无扫描",
    disabled: "超时检查已关闭",
    uncertain: "时序不确定",
    log_unavailable: "日志不可用",
    frame_unverified: "坐标系未核实",
    tf_covered: "录制侧可计算",
    tf_unresolved: "变换尚未核实",
    tf_error_nearby: "邻近变换错误",
    no_matching_log: "未命中日志",
    repeated_stamp: "时间戳重复",
    advancing_stamp: "时间戳递增",
    first_after_event: "首帧晚到",
    history_unclear: "历史记录不足",
  };
  const why = {
    map_channels: "识别已录制的通道",
    verify_clock: "确认不同通道能否对齐",
    locate_stop: "定位指令变化的边界",
    verify_goal: "核实目标是否已结束",
    separate_monitor_stop: "核对保护停车与无效源",
    check_delivery: "区分首帧晚到与时间戳停滞",
    check_log: "检查附近有无匹配的错误",
    resolve_transform: "核实查询时刻各条边的覆盖",
  };
  const receipts = trace.receipts.filter((r) => !r.cached_from);
  const describeStep = (e) => {
    const g = e.guidance;
    for (const b of list.children)
      b.setAttribute("aria-pressed", String(b.dataset.step === String(e.step)));
    const intent = trace.events.find((x) => x.step === e.step && x.kind === "intent");
    const actual = intent
      ? toolNames[intent.tool]
      : trace.events.some((x) => x.step === e.step && x.kind === "rejected")
        ? "退回修正"
        : trace.accepted?.kind === "collect"
          ? "申请补采"
          : "提交判断";
    detail.replaceChildren(
      node(
        "div",
        "plan-meta",
        pair("决策前 · 第 " + e.step + " 步", "可用 " + g.steps_left + " 步（含本步）"),
        pair("剩余工具次数", g.tools_left + " / " + trace.limits.tools),
        pair("本步实际选择", actual),
      ),
    );
    const grid = node("div", "plan-columns");
    const states = node("div", "", node("h3", "", "候选原因 · 本步执行前"));
    for (const c of g.candidates) {
      const row = node(
        "div",
        "plan-row",
        node("b", "", names[c.name]),
        node("span", c.status, statuses[c.status] + " · " + signals[c.signal]),
      );
      for (const number of c.references) {
        const r = receipts[number - 1];
        row.append(
          button("回执 " + number, () => dialog(toolNames[r.tool], pretty(r)), "link", "file"),
        );
      }
      states.append(row);
    }
    if (!g.candidates.length) states.append(node("p", "audit-note", "当前证据不适用无效源追查。"));
    const choices = node("div", "", node("h3", "", "建议检查 · 按优先级排列"));
    g.options.forEach((o, i) =>
      choices.append(
        node(
          "div",
          "plan-row",
          node("b", "", i + 1 + "　" + toolNames[o.tool]),
          node("span", "", why[o.reason]),
          node("small", "", o.executions + " 次 · 上限 " + o.timeout_ms + " ms"),
        ),
      ),
    );
    if (!g.options.length)
      choices.append(
        node(
          "p",
          "audit-note",
          g.tools_left === 0 ? "工具额度已用完。核对已取得的证据。" : "当前没有可推荐的新检查。",
        ),
      );
    grid.append(states, choices);
    detail.append(grid);
  };
  for (const e of requests) {
    const b = button(String(e.step), () => describeStep(e), "plan-step");
    b.dataset.step = e.step;
    b.setAttribute("aria-label", "查看第 " + e.step + " 步决策");
    list.append(b);
  }
  panel.append(node("div", "heading", heading("调查决策回放", "path"), list), detail);
  describeStep(requests.findLast((e) => e.guidance.options.length > 1) ?? requests.at(-1));
}
function showCapture() {
  const plan = doc.capture_plan;
  if (!plan) return;
  const panel = $("capture");
  panel.hidden = false;
  const origin = {
    manifest: "录制清单",
    parameters: "部署参数",
    suggested: "建议名称 · 需确认",
    unmapped: "需补充映射",
  };
  const rows = node("div", "capture-streams");
  for (const s of plan.streams) {
    rows.append(
      node(
        "div",
        "plan-row",
        node("b", "", s.role === "source" ? "其他观测源" : roles[s.role][0]),
        node("code", "", s.topic ?? "待确认"),
        node("small", "", origin[s.origin]),
      ),
    );
  }
  panel.append(
    node(
      "div",
      "heading",
      heading("现场补采单", "file"),
      button(
        "导出补采单",
        () => downloadJson(JSON.stringify(plan, null, 2), "capture"),
        "btn",
        "download",
      ),
    ),
    node(
      "div",
      "capture-grid",
      node(
        "div",
        "capture-summary",
        node("strong", "", plan.instruction),
        pair("参考录制窗口 · 左闭右开", ms(plan.window.start_ns) + " — " + ms(plan.window.end_ns)),
        pair("监测事件", plan.anchor_ns ? ms(plan.anchor_ns) : "未确认"),
        node(
          "small",
          "",
          (plan.include_startup ? "另保留启动阶段的记录。" : "") +
            "仅供人工复核，不会启动设备采集。导出包含现场话题名。",
        ),
      ),
      rows,
    ),
  );
}

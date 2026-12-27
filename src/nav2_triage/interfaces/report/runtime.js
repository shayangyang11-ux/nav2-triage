// Per-step measurement is read from the replay-checked ledger, never recomputed from wall clocks.
function showRuntime(host) {
  const ledger = doc.runtime;
  if (!ledger) return;
  const cloud = ledger.accounting === "provider_tokens";
  const units = cloud ? "tokens" : "字节";
  const outcomes = {
    submitted: "提交判断",
    collected: "申请补采",
    failed: "执行失败",
    refused: "模型拒答",
    cancelled: "已取消",
  };
  const label = (v) => toolNames[v] ?? { submit: "提交判断", collect: "申请补采" }[v] ?? v ?? "—";
  const time = (v) => (v == null ? "—" : (v / 1000).toFixed(3));
  const max = Math.max(1, ...ledger.steps.map((r) => (r.model_us ?? 0) + (r.tool_us ?? 0)));
  const box = node(
    "section",
    "card runtime",
    node(
      "div",
      "heading",
      heading("分步耗时与用量", "clock"),
      button(
        "导出运行明细",
        () => downloadJson(JSON.stringify(ledger, null, 2), "runtime"),
        "btn",
        "download",
      ),
    ),
    node(
      "div",
      "run-legend",
      node("b", "", outcomes[ledger.outcome]),
      node("span", "model-dot", cloud ? "模型响应" : "脚本响应"),
      node("span", "tool-dot", "工具调用"),
      node("span", "", "缓存命中 " + trace.metrics.cache_hits + " 次"),
      node("span", "", cloud ? "估算费用 · CNY" : "本地离线 · 无模型费用"),
    ),
  );
  for (const r of ledger.steps) {
    const bar = node("div", "runtime-bar");
    const fig = svg(
      "svg",
      { viewBox: "0 0 240 8", preserveAspectRatio: "none", "aria-hidden": "true" },
      bar,
    );
    const w = (v) => (240 * (v ?? 0)) / max;
    svg("rect", { x: 0, y: 0, width: w(r.model_us), height: 8, fill: "#3566d2" }, fig);
    svg("rect", { x: w(r.model_us), y: 0, width: w(r.tool_us), height: 8, fill: "#07877e" }, fig);
    const choice = node(
      "div",
      "runtime-choice",
      node("strong", "", String(r.step).padStart(2, "0") + "　" + label(r.selected)),
      node(
        "small",
        "",
        r.outcome + (r.cache_hit ? " · 缓存" : "") + " · " + r.attempts + " 次请求",
      ),
    );
    const detail = () =>
      dialog(
        "第 " + r.step + " 步 · 调度与用量",
        node(
          "div",
          "metadata",
          pair("候选顺序", r.ranked.map(label).join(" → ") || "—"),
          pair("实际动作", label(r.selected)),
          pair("工具执行次数", r.executions),
          pair("输入 / 输出 · " + units, r.input_units + " / " + r.output_units),
        ),
        pretty(r),
      );
    const row = button("", detail, "runtime-row");
    row.append(
      choice,
      bar,
      pair("响应 / 工具 · ms", time(r.model_us) + " / " + time(r.tool_us)),
      pair("输入 / 输出 · " + units, r.input_units + " / " + r.output_units),
      pair(
        cloud ? "估价 · CNY" : "步骤耗时",
        cloud
          ? r.cost_microcny == null
            ? "待核账"
            : (r.cost_microcny / 1e6).toFixed(6)
          : r.elapsed_ms + " ms",
      ),
      icon("arrow"),
    );
    box.append(row);
  }
  box.append(
    node(
      "p",
      "audit-note",
      "点击步骤查看候选工具和实际选择。色条只计已测量的响应与工具调用。步骤耗时还包括调度、校验和持久化等开销。缺失计时以横线标记。",
    ),
  );
  host.append(box);
}

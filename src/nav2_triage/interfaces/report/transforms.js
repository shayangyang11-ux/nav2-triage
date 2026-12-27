// Times are integer nanoseconds. Only the final dimensionless pixel ratio uses Number.
function showTransforms() {
  const result = doc.transform_review;
  if (!result) return;
  const panel = $("transforms");
  panel.hidden = false;
  const labels = {
    available: "录制侧可计算",
    static: "静态",
    exact: "精确命中",
    interpolated: "插值",
    past_extrapolation: "向过去外推",
    future_extrapolation: "向未来外推",
    sampling_gap: "采样间隙过大",
    disconnected: "坐标系未连通",
    conflicting_tree: "变换定义冲突",
    cycle: "坐标系成环",
    depth_limit: "路径超出深度上限",
    no_common_time: "无公共时刻",
    invalid_data: "变换数据无效",
    missing_context: "缺少查询依据",
    unverified_clock: "时间基准未确认",
    invalid_query: "查询时间不符合配置",
    missing_tf: "事件前无变换记录",
  };
  const actions = {
    available: "核实节点缓存和实际接收顺序。录制侧可计算不能证明节点查询成功。",
    past_extrapolation: "补录更早的动态变换，核对缓存保留时长和扫描时钟。",
    future_extrapolation: "核对变换发布时间及链路延迟。监测事件之后才录到的样本不参与计算。",
    sampling_gap: "相邻采样超过本次调查的插值上限。tf2 仍可能插值，请核对丢帧和采样频率。",
    disconnected: "核对断点两侧的父坐标系及启动阶段的 /tf_static 录制。",
    unverified_clock: "确认动态变换消息头与录制时钟同源。",
    missing_context: "补充实际查询时间、扫描帧及对应的部署快照。",
    invalid_query: "检查底盘运动补偿模式与目标时刻。",
    missing_tf: "核对话题映射、消息类型、录制起点与静态变换留存。",
  };
  const ok = result.status === "available";
  const param = snap.deployment.transform_query;
  panel.append(
    node(
      "div",
      "heading",
      heading("时序变换链", "branch"),
      node("strong", "audit-state " + (ok ? "consistent" : "limited"), labels[result.status]),
    ),
  );
  const time = (t) => (t == null ? "—" : ms(t));
  const mode = {
    fixed_frame: "固定坐标系 · 双时刻",
    latest_common: "最新公共时刻",
    unknown: "待确认",
  };
  panel.append(
    node(
      "div",
      "audit-meta",
      pair("查询方式", mode[result.mode]),
      pair("录制截止（不含）", time(result.cutoff_ns)),
      pair("插值间隙上限", time(param.max_interpolation_gap_ns)),
      pair("节点等待容差", time(result.tolerance_ns)),
    ),
  );
  if (result.nearby_log_id) {
    const log = byId.get(result.nearby_log_id);
    panel.append(
      node(
        "div",
        "audit-issue",
        node("b", "", "日志线索 · 事件前 " + ms(BigInt(result.cutoff_ns) - stamp(log))),
        node(
          "span",
          "",
          ok
            ? "录制可计算，但存在匹配的 TF 错误。需核实调用者和现场缓存。"
            : "存在匹配的 TF 错误，不能单独证明调用者或停车原因。",
        ),
        recordLink(log),
      ),
    );
  }
  const refButton = (ref) => {
    const row = byId.get(ref.evidence_id);
    const t = row.sample.transforms[ref.index];
    const link = recordLink(row);
    link.append(" [" + ref.index + "]");
    link.title = t.child + " → " + t.parent + " · " + t.stamp_ns + " ns";
    return link;
  };
  const marks = result.legs
    .flatMap((l) => [l.time_ns, ...l.steps.flatMap((s) => [s.earliest_ns, s.latest_ns])])
    .filter((t) => t != null)
    .map(BigInt);
  const min = marks.reduce((a, b) => (a < b ? a : b), marks[0]),
    max = marks.reduce((a, b) => (a > b ? a : b), marks[0]);
  const x = (t) =>
    max === min ? 120 : 8 + Number(((BigInt(t) - min) * 22400n) / (max - min)) / 100;
  for (const leg of result.legs) {
    const card = node("div", "tf-leg");
    const label = leg.time_ns == null ? "静态路径或时间未定" : "查询 " + time(leg.time_ns);
    card.append(
      node(
        "div",
        "tf-head",
        node("b", "", leg.source + " → " + leg.target),
        node("span", "mono", label),
        node("span", "", labels[leg.status]),
      ),
    );
    if (leg.frontier.length)
      card.append(node("p", "audit-issue", "涉及坐标系 · " + leg.frontier.join(" / ")));
    if (leg.conflicts.length) card.append(node("div", "tf-links", ...leg.conflicts.map(refButton)));
    for (const step of leg.steps) {
      const name = step.inverse
        ? step.parent + " → " + step.child
        : step.child + " → " + step.parent;
      const valid = ["static", "exact", "interpolated"].includes(step.status);
      const edge = node(
        "div",
        "tf-edge",
        node(
          "div",
          "",
          node("b", "", name),
          node("small", "", labels[step.status] + (step.inverse ? " · 逆变换" : "")),
        ),
      );
      const range = node("div", "tf-range");
      if (step.status === "static") range.append(node("small", "", "静态变换 · 无需插值"));
      else {
        const paper = svg(
          "svg",
          {
            viewBox: "0 0 240 18",
            role: "img",
            "aria-label": "青色表示采样范围，竖线标记查询时刻",
          },
          range,
        );
        const line = (a, b, color, width) =>
          svg(
            "line",
            {
              x1: a,
              x2: b,
              y1: 9,
              y2: 9,
              stroke: color,
              "stroke-width": width,
              "stroke-linecap": "round",
            },
            paper,
          );
        line(8, 232, "#e4ebf4", 4);
        line(x(step.earliest_ns), x(step.latest_ns), "#138a86", 5);
        const at = x(leg.time_ns);
        svg(
          "line",
          {
            x1: at,
            x2: at,
            y1: 1,
            y2: 17,
            stroke: valid ? "#2157ce" : "#be451c",
            "stroke-width": 3,
          },
          paper,
        );
        range.append(
          node(
            "small",
            "mono",
            time(step.earliest_ns) +
              " – " +
              time(step.latest_ns) +
              (step.gap_ns ? " · 间隙 " + time(step.gap_ns) : ""),
          ),
        );
      }
      edge.append(range, node("div", "tf-links", ...step.refs.map(refButton)));
      card.append(edge);
    }
    panel.append(card);
  }
  if (result.pose)
    panel.append(
      node(
        "div",
        "tf-pose",
        pair("平移 XYZ · m", result.pose.translation.map(fmt).join("  /  ")),
        pair("旋转四元数 XYZW", result.pose.rotation_xyzw.map(fmt).join("  /  ")),
      ),
    );
  panel.append(
    node(
      "p",
      "audit-note",
      actions[result.status] ?? "核对变换发布者、父子关系和时间戳。保留未决状态。",
    ),
    node(
      "div",
      "links",
      button("查看变换证据", () => dialog("变换链 · 纳秒原值", pretty(result)), "link", "code"),
      ...result.evidence_ids.slice(0, 2).map((id) => recordLink(byId.get(id))),
    ),
  );
}

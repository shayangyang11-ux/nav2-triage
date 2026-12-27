// The browser displays the verified audit. It does not evaluate ROS parameters.
const review = diag?.configuration;
const scanThreshold = review
  ? ["consistent", "limited"].includes(review.status)
    ? review.timeout_ns
    : null
  : snap.deployment?.source_timeout_ns;

function showConfiguration() {
  if (!review || !snap.parameters) return;
  const panel = $("configuration");
  panel.hidden = false;
  const { settings, binding, sha256 } = snap.parameters;
  const state = {
    consistent: "配置一致",
    conflict: "配置冲突",
    missing: "缺少配置",
    limited: "无法唯一归因",
  };
  const issues = {
    snapshot_missing: "未提供参数快照",
    event_unavailable: "缺少可对齐的监测事件，只能核对静态配置",
    node_missing: "快照内没有指定节点",
    parameter_missing: "缺少必要参数",
    topic_mismatch: "实际话题与参数不符，请检查重映射",
    source_unmapped: "没有扫描源匹配录制话题",
    source_disabled: "匹配的扫描源未启用",
    source_ambiguous: "同一话题绑定了多个已启用的扫描源",
    frame_mismatch: "目标坐标系不一致",
    timeout_mismatch: "声明的超时与参数快照不一致（ns）",
    zones_mismatch: "声明的停车区域与快照不一致",
    zone_unknown: "监测事件引用了快照中没有的区域",
    zone_disabled: "监测事件引用的区域已禁用",
    zone_not_stop: "区域动作与停车事件不一致",
    no_timeout_source: "没有启用且超时非零的观测源可解释此事件",
    multiple_sources: "多个观测源都可能触发停车，需要分别核查",
    source_not_responsible: "映射的扫描源关闭了超时检查，需核查其他源",
  };
  const head = node(
    "div",
    "heading",
    heading("部署配置核查", "file"),
    node("strong", "audit-state " + review.status, state[review.status]),
  );
  panel.append(head);
  const meta = node(
    "div",
    "audit-meta",
    pair("节点 · Nav2 Jazzy", binding.node),
    pair("匹配的扫描源", review.selected_source),
    pair("启用的停车区域", settings ? review.stop_zones.join("、") || "无" : null),
    pair("变换容差", settings ? ms(settings.transform_tolerance_ns) : null),
  );
  panel.append(meta);
  for (const i of review.issues) {
    const row = node(
      "div",
      "audit-issue",
      node("b", "", issues[i.code] ?? i.code),
      node("code", "", i.setting),
    );
    if (i.expected != null) row.append(node("span", "", "清单或事件要求 · " + i.expected));
    if (i.actual != null) row.append(node("span", "", "快照 · " + (i.actual || "无")));
    panel.append(row);
  }
  if (settings) {
    const origins = { source: "源级覆盖", node: "继承节点", jazzy_default: "版本默认" };
    const list = node("div", "audit-sources");
    for (const s of settings.sources) {
      const selected = s.name === review.selected_source;
      const line = node(
        "div",
        "audit-source" + (selected ? " selected" : ""),
        node("b", "", s.name + " · " + s.kind),
        node("code", "", s.topic),
        node("span", "", s.enabled ? "已启用" : "已禁用"),
        node("strong", "", s.timeout_ns === "0" ? "超时关闭" : ms(s.timeout_ns)),
        node("span", "", origins[s.timeout_origin]),
      );
      list.append(line);
    }
    panel.append(list);
    panel.append(
      node(
        "p",
        "audit-note",
        "节点超时 " +
          ms(settings.node_timeout_ns) +
          " · 基准坐标系 " +
          settings.base_frame +
          "。核查依据为提供的快照，未验证运行时变更和障碍物几何。",
      ),
    );
  }
  const links = node("div", "links");
  const event = diag.observation.evidence_ids
    .map((id) => byId.get(id))
    .find((e) => e.role === "monitor");
  if (event) links.append(recordLink(event));
  if (sha256)
    links.append(
      button(
        "快照与参数来源",
        () =>
          dialog(
            "参数快照 · " + binding.node,
            pair("SHA-256", sha256),
            node("p", "", "defaults 列出使用 Jazzy 默认值的字段。未提取的参数不在此显示。"),
            pretty(snap.parameters),
          ),
        "link",
        "code",
      ),
    );
  if (links.childNodes.length) panel.append(links);
}

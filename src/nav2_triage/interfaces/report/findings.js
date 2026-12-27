const titles = {
  configuration_missing: "缺少部署配置，暂缓停车归因",
  configuration_conflict: "监测事件与部署配置不一致",
  navigation_unavailable: "导航检查不可用，暂缓停车归因",
  observation_unavailable: "保护与观测检查不可用，暂缓停车归因",
  unverified_odometry: "里程计缺少可核实的运动反馈",
  incompatible_motion_command: "运动指令与底盘能力不符",
  invalid_source_with_stale_scan: "扫描观测过期，监测器报告无效源",
  configured_polygon_stop: "已配置的保护区域触发停车",
  time_not_comparable: "时钟不可比，暂缓停车归因",
  continuous_odometry_motion: "里程计持续报告运动",
  unconfirmed_motion_transition: "无法确认从运动到静止的变化",
  incomplete_velocity_chain: "速度链证据不完整",
  unresolved_goal: "导航目标状态未确认",
  conflicting_monitor_events: "监测器事件存在冲突",
  conflicting_stop_signals: "导航目标与停车信号不一致",
  inconsistent_response_time: "指令与运动的响应时间不一致",
  goal_succeeded: "导航成功后停车",
  goal_canceled: "导航取消后停车",
  no_unique_boundary: "无法唯一定位速度变化边界",
  monitor_chain_conflict: "监测器信号与速度变化位置冲突",
  invalid_source_unresolved: "监测器报告无效源，原因待核查",
  polygon_and_scan_conflict: "保护区域与扫描观测冲突",
  unverified_polygon_stop: "保护区域停车信号待核查",
  adjacent_motion_divergence: "相邻速度信号出现分歧",
  command_stream_gap: "录制中速度指令中断，随后下游停车",
};
const words = {
  monitor_configuration_unverified: "当前配置无法支持对该监测事件的归因。",
  capture_monitor_parameters: "补采事发版本的监测器参数快照，核对节点全名和命名空间。",
  reconcile_monitor_parameters: "核对运行时参数、启动重映射与录制时段，确认配置来自同一部署。",
  source_attribution_unverified: "当前扫描不足以确定是哪一个观测源触发停车。",
  capture_enabled_sources: "补录每个启用源的接收时间、状态和变换查询结果。",
  check_navigation_capability_and_recording:
    "请确认导航能力声明，并检查目标状态话题是否映射、录制且可解码。",
  check_monitor_and_scan_capabilities: "请核对障碍检测和激光扫描能力，补充监测状态及扫描记录。",
  collect_independent_odometry: "请提供基于传感器的里程计，确认反馈来源后再判断停车。",
  check_command_mapping_and_kinematics: "请核对底盘配置、速度分量、转角单位和控制器接口。",
  recording_loss_not_excluded: "此处只定位录制中的断流，仍可能存在录制丢包。",
  check_publisher_and_recording: "对照发布端日志、订阅 QoS 与录制丢包统计，核实断流位置。",
  mechanism_supported: "有机制证据",
  expected_stop: "符合预期停车",
  boundary_localized: "已定位边界",
  no_stop_observed: "未观测到停车",
  inconclusive: "证据不足",
  failed: "调查失败",
  cancelled: "调查已取消",
  simulation: "仿真时钟",
  system: "系统时钟",
  unknown: "未知时钟",
  upstream_to_smoothed: "上游指令 → 平滑指令",
  upstream_to_output: "上游指令 → 输出指令",
  upstream_to_arbiter: "上游指令 → 仲裁输出",
  smoothed_to_arbiter: "平滑指令 → 仲裁输出",
  arbiter_to_smoothed: "仲裁输出 → 平滑指令",
  arbiter_to_output: "仲裁输出 → 输出指令",
  smoothed_to_output: "平滑指令 → 输出指令",
  output_to_odometry: "输出指令 → 里程计",
  tf_failure_or_other_source_not_excluded: "尚未排除 TF 变换失败或其他观测源异常。",
  record_time_is_not_monitor_execution_time: "录制时间不能代表监测器的实际执行时间。",
  check_tf_and_enabled_sources: "核查 TF 变换及监测器启用的观测源。",
  verify_sensor_clock_and_transport: "核对传感器时钟和消息传输延迟。",
  physical_obstacle_not_independently_verified: "未独立验证现场是否存在实体障碍物。",
  verify_recording_clocks_and_sequence: "核对各通道的时钟域、记录来源与写入顺序。",
  capture_continuous_odometry_before_and_after_stop: "补采覆盖停车前后的连续里程计数据。",
  odometry_only: "只依据里程计反馈判断运动状态。",
  check_goal_uuid_and_action_transitions: "核查目标 UUID 和动作状态转换。",
  check_monitor_transition_order: "核查监测器状态切换顺序。",
  correlate_goal_monitor_and_motion: "对齐目标、监测器和运动信号。",
  verify_command_to_odometry_delay: "核查指令到里程计反馈的延迟。",
  temporal_association_only: "仅确认时间关联。",
  check_stage_timestamps_and_controller_events: "核查各级时间戳与控制器事件。",
  verify_monitor_routing_and_timing: "核查监测器路由和执行时序。",
  invalid_source_is_not_a_sensor_diagnosis: "无效源提示无法单独证明传感器故障。",
  verify_source_timeout_and_scan_history: "核对观测源超时设置和扫描历史。",
  verify_polygon_source_and_timestamps: "核对保护区域的观测源和时间戳。",
  confirm_polygon_configuration_and_scan: "确认保护区域配置与扫描数据。",
  no_causal_attribution: "信号分歧只表明变化位置，原因尚未确认。",
  collect_module_state_at_boundary: "补采边界两侧模块的运行状态。",
};
function describe(code) {
  if (code.startsWith("capture_continuous:"))
    return "补采连续数据 · " + roles[code.split(":")[1]][0];
  return words[code] ?? code;
}
// Group the exact references emitted by the domain rules, including pre-window samples.
const groups = new Map();
if (diag && comparable) {
  for (const motion of diag.velocity_chain)
    groups.set(motion.role, {
      label: roles[motion.role][0],
      result: motion,
      ids: new Set(motion.evidence_ids),
    });
  for (const [key, label] of [
    ["navigation", "导航目标"],
    ["observation", "监测与扫描"],
  ]) {
    groups.set(key, { label, result: diag[key], ids: new Set(diag[key].evidence_ids) });
  }
}
function showProof() {
  const body = node(
    "div",
    "",
    node("b", "", $("title").textContent),
    node("p", "mono", decision.reason),
  );
  if (comparable) {
    const { scan_age_ns: age, evidence_ids: refs } = diag.observation;
    const timeout = scanThreshold;
    if (age != null) {
      const linked = refs.map((id) => byId.get(id));
      const scan = linked.find((e) => e.role === "observation");
      const anchor =
        linked.find((e) => e.role === "monitor") ??
        diag.velocity_chain
          .slice(-2)
          .map((m) => samples[m.role].find((e) => e.sample.log_ns === m.onset_ns))
          .find(Boolean);
      const calc = node(
        "div",
        "formula",
        node("b", "", "判定时的扫描年龄　" + ms(age)),
        node("p", "", "基准记录时间 − 扫描消息头时间"),
        node(
          "p",
          "mono",
          anchor.sample.log_ns + " − " + scan.sample.header_ns + " = " + age + " ns",
        ),
        node(
          "p",
          "",
          "超时阈值 " +
            (timeout == null ? "未核实" : ms(timeout)) +
            " · 对齐容差 " +
            ms(rules.alignment_ns),
        ),
      );
      for (const row of [anchor, scan])
        calc.append(
          button(
            roles[row.role][0] + " #" + row.sample.ordinal,
            () => {
              document.querySelector("dialog").close();
              selectRecord(row, true);
            },
            "ref",
            "focus",
          ),
        );
      body.append(calc);
    }
    body.append(
      node("h3", "", "速度与观测依据"),
      node(
        "p",
        "",
        "平面速度 ≤ " +
          rules.zero_linear_m_s +
          " m/s，角速度绝对值 ≤ " +
          rules.zero_angular_rad_s +
          " rad/s。静止至少持续 " +
          ms(rules.min_stop_ns) +
          "，采样间隔上限 " +
          ms(rules.max_gap_ns) +
          "。",
      ),
    );
    if (hasSteering)
      body.append(node("p", "", "车速按绝对值判断静止。转角 δ 单独显示，停车时可以保持非零转角。"));
    for (const [key, { label, result, ids }] of groups) {
      const open = button(
        ids.size + " 条记录",
        () => {
          document.querySelector("dialog").close();
          resetFilters();
          $("finding").value = key;
          view("library");
          $("library").scrollIntoView({ block: "start" });
        },
        "ref",
        "database",
      );
      open.disabled = !ids.size;
      const detail = [
        result.state,
        result.issue,
        result.onset_ns ? "起点 " + ms(BigInt(result.onset_ns) - start) : null,
        result.sustained_ns ? "持续 " + ms(result.sustained_ns) : null,
      ]
        .filter(Boolean)
        .join(" · ");
      body.append(
        node(
          "div",
          "proof-row",
          node("div", "", node("b", "", label), node("p", "", detail)),
          open,
        ),
      );
    }
  } else {
    body.append(
      node("h3", "", "时钟未通过检查"),
      node("p", "", snap.clock.blockers.join(" · ")),
      pretty(snap.clock),
    );
  }
  dialog("判断依据 · " + rules.version, body);
}
function drawRoute() {
  if (!diag) return;
  const route = $("route");
  route.hidden = false;
  const states = {
    moving: "持续运动",
    stopped: "已停",
    missing: "缺少记录",
    blocked: "无法比较",
    ambiguous: "变化不明",
    incomplete: "覆盖不足",
  };
  for (const [index, stage] of diag.velocity_chain.entries()) {
    if (index) {
      const edge = motionRoles[index - 1] + "_to_" + stage.role;
      route.append(node("span", edge === decision.boundary ? "edge active" : "edge", "→"));
    }
    const track = samples[stage.role].filter((e) => e.phase === "event");
    const focus = track.find((e) => e.sample.log_ns === stage.onset_ns) ?? track.at(-1);
    const part = node(
      "button",
      "stage " + stage.state,
      node("b", "", roles[stage.role][0]),
      node("span", "", states[stage.state]),
    );
    part.title = focus ? "定位至对应采样" : "查看通道映射";
    part.onclick = () => (focus ? selectRecord(focus, true) : info());
    route.append(part);
  }
}
function showHypotheses() {
  if (!doc.hypotheses?.length) return;
  const container = $("hypotheses");
  container.hidden = false;
  const spec = snap.deployment.investigation;
  const names = {
    scan_timeout: "扫描过期",
    scan_delivery: "扫描到达或时间戳异常",
    tf_lookup: "坐标变换失败",
  };
  const status = {
    supported: "有证据支持",
    counterevidence: "存在反证",
    lead: "有线索",
    unresolved: "待核实",
  };
  const facts = {
    tf_covered: "录制中的变换链可计算。仍需核实节点缓存、实际查询时刻及其他观测源。",
    tf_unresolved: "录制侧未能可靠重建变换。请查看变换链中的具体限制。",
    stale: "最近扫描的观测年龄超出配置阈值。其他观测源仍可能触发停车。",
    fresh: "按录制时间计算，最近扫描仍在有效期内。节点实际收到的帧可能不同。",
    missing: "本次录制范围内，监测事件前没有扫描可供计算。",
    uncertain: "现有时序或配置不足以判断扫描是否过期。",
    disabled: "给定配置关闭了超时检查。",
    not_checked: "本轮未执行这项检查。",
    log_unavailable: "没有可供核查的节点日志。",
    first_after_event: "本段录制的第一帧扫描晚于监测事件。仍需排查录制遗漏。",
    repeated_stamp: "事发前连续三条扫描的录制时间不同，消息时间戳相同。",
    advancing_stamp: "事发前三条扫描的时间戳依次递增。节点接收状态未知。",
    history_unclear: "缺少三条时序明确、坐标系匹配的连续记录，或时间戳变化不明确。",
    tf_error_nearby: "事件前出现匹配的 TF 错误。无法凭日志确认调用者或停车原因。",
    no_matching_log: "关联窗口内未发现符合条件的错误。仍可能存在变换失败。",
    frame_unverified: "无法将事发前的扫描与指定源坐标系可靠关联。",
  };
  const next = {
    verify_source_settings: "核对当时启用的观测源与各自的超时阈值。",
    capture_scan_delivery: "补采启动至事发期间的扫描、发布端时间戳与节点接收记录。",
    replay_tf: "用 /tf 和 /tf_static 复核查询时刻的变换链与容差。",
    capture_tf: "补采节点日志、/tf、/tf_static 和实际查询时间。",
  };
  container.append(
    node(
      "div",
      "heading",
      heading("候选原因与证据", "branch"),
      node(
        "span",
        "",
        spec.source_frame +
          " → " +
          spec.target_frame +
          " · 日志窗口为事件前 " +
          ms(rules.alignment_ns),
      ),
    ),
  );
  for (const h of doc.hypotheses) {
    const rows = h.evidence_ids.map((id) => byId.get(id));
    const event = rows.find((e) => e.role === "monitor");
    const log = rows.find((e) => e.role === "rosout");
    const scan = rows.find((e) => e.role === "observation");
    let detail = facts[h.signal];
    if (h.signal === "tf_error_nearby")
      detail = spec.logger + " · 提前 " + ms(stamp(event) - stamp(log)) + "。" + detail;
    if (h.signal === "first_after_event")
      detail = "晚到 " + ms(stamp(scan) - stamp(event)) + "。" + detail;
    if (["stale", "fresh"].includes(h.signal))
      detail = ms(diag.observation.scan_age_ns) + " / 阈值 " + ms(scanThreshold) + "。" + detail;
    const label = node(
      "div",
      "",
      node("strong", "", names[h.name]),
      node("span", h.status, status[h.status]),
    );
    const body = node("div", "", node("p", "", detail), node("p", "", next[h.next_check]));
    if (rows.length) body.append(node("div", "anchors", ...rows.map(recordLink)));
    container.append(node("div", "hypothesis", label, body));
  }
}
function overview() {
  showPlanning();
  showCapture();
  showTransforms();
  showConfiguration();
  showHypotheses();
  drawRoute();
  $("count").textContent = records.length;
  $("run").textContent = "RUN  " + trace.run_id;
  $("title").textContent = decision
    ? (titles[decision.reason] ?? decision.reason)
    : "调查未发布诊断结论";
  const status = decision?.verdict ?? trace.status;
  $("verdict").textContent = words[status];
  $("verdict").className = "badge " + status;
  if (doc.rule_fallback) {
    $("intro").after(
      node(
        "section",
        "card blocker",
        node("b", "", "云端调查失败 · 以下仅为本地规则结果"),
        node("p", "", titles[doc.rule_fallback.reason] ?? doc.rule_fallback.reason),
        node("p", "", doc.rule_fallback.limitations.map(describe).join(" ")),
      ),
    );
  }
  const domain = comparable ? words[records[0].clock.domain] : "时钟未对齐";
  $("meta").append(
    node("b", "mono", snap.incident_id),
    node("span", "", domain),
    node("span", "", "事件窗口 " + ms(end - start)),
    node("span", "", records.length + " 条记录"),
    node("span", "mono", rules.version),
  );
  if (doc.cloud) $("meta").append(node("span", "mono", doc.cloud.disclosure.profile.model));
  if (doc.plan)
    $("meta").append(
      node("span", "mono", doc.plan.device_id + " · " + doc.plan.enabled_tools.length + " 项检查"),
    );
  if (profile) {
    const kinds = {
      differential: "差速",
      skid_steer: "滑移转向",
      omnidirectional: "全向",
      ackermann: "阿克曼",
    };
    const source = { measured: "测量反馈", open_loop: "开环推算", unknown: "反馈待核实" };
    $("meta").append(
      node("span", "", kinds[profile.kinematics] + " · " + source[profile.odometry_source]),
    );
  }
  for (const [name, key, ico] of [
    ["判断限制", "limitations", "alert"],
    ["下一步", "next_steps", "arrow"],
  ]) {
    const col = node("div", "", heading(name, ico));
    const items = decision?.[key] ?? [];
    if (items.length) {
      for (const item of items) col.append(node("p", "", describe(item)));
    } else col.append(node("p", "", decision ? "本次判断未列出额外事项。" : trace.reason));
    $("notes").append(col);
  }
  $("boundary").append(
    node("span", "", "变化边界"),
    node("strong", "", words[decision?.boundary] ?? "未定位"),
  );
}
function events() {
  const out = [];
  function add(e, title, detail) {
    if (e) out.push({ e, title, detail });
  }
  if (diag && comparable) {
    const nav = diag.navigation;
    const navName = {
      executing: "导航目标执行中",
      succeeded: "导航目标成功",
      canceled: "导航目标取消",
      aborted: "导航目标中止",
    };
    if (nav.evidence_ids.length && nav.state !== "blocked")
      add(
        byId.get(nav.evidence_ids.at(-1)),
        navName[nav.state] ?? "导航目标待核查",
        "目标状态 · " + nav.state,
      );
    const obs = diag.observation;
    const refs = obs.evidence_ids.map((id) => byId.get(id));
    const scan = refs.find((e) => e.role === "observation");
    const monitor = refs.find((e) => e.role === "monitor");
    for (const h of doc.hypotheses ?? []) {
      const rows = h.evidence_ids.map((id) => byId.get(id));
      if (h.signal === "tf_error_nearby")
        add(
          rows.find((e) => e.role === "rosout"),
          "变换查询错误",
          "时间关联 · 根因待核实",
        );
      if (h.signal === "first_after_event")
        add(
          rows.find((e) => e.role === "observation"),
          "录制中首次出现扫描",
          "晚于监测器请求",
        );
    }
    if (obs.state !== "blocked") {
      const timeout = scanThreshold;
      const age = obs.scan_age_ns;
      const label = {
        stale: "扫描观测过期",
        fresh: "扫描观测有效期内",
        disabled: "观测超时检查已关闭",
      };
      add(
        scan,
        label[obs.state] ?? "扫描时间待核查",
        age == null
          ? (obs.issue ?? "时间未确认")
          : "观测年龄 " + ms(age) + (timeout ? " / 阈值 " + ms(timeout) : ""),
      );
      add(
        monitor,
        obs.monitor?.action_type === 1 ? "监测器请求停车" : "监测器状态",
        obs.monitor?.polygon_name || obs.issue || "动作 " + obs.monitor?.action_type,
      );
    }
    for (const motion of diag.velocity_chain) {
      const role = motion.role;
      const rows = motion.evidence_ids.map((id) => byId.get(id));
      if (motion.onset_ns != null) {
        const target = rows.find((e) => e.sample.log_ns === motion.onset_ns);
        add(
          target,
          role === "odometry" ? "里程计报告静止" : roles[role][0] + "进入零速区间",
          "持续 " + ms(motion.sustained_ns) + " · " + target.topic,
        );
      } else if (motion.state !== "moving" || role === "odometry") {
        add(
          rows.at(-1),
          roles[role][0] + (motion.state === "moving" ? "持续运动" : "证据不足"),
          motion.state,
        );
      }
    }
    out.sort((a, b) => Number(stamp(a.e) - stamp(b.e)));
  }
  if (!comparable) {
    document.querySelector(".chain h2").replaceChildren(icon("alert"), "时钟检查");
    $("order").textContent = "禁止跨通道比较";
    const blockers = {
      mixed_domains: "存在多个时钟域",
      multiple_sources: "存在多个记录来源",
      insufficient_event_roles: "窗口内有效通道不足",
      unknown_domain: "时钟域未声明",
      nonmonotonic_record_order: "记录时间倒退",
    };
    for (const code of snap.clock.blockers) {
      $("events").append(
        node(
          "div",
          "blocker",
          node("b", "", blockers[code] ?? "通道时间异常"),
          node("p", "mono", code),
        ),
      );
    }
    $("boundary").hidden = true;
    return records.find((e) => e.phase === "event") ?? records[0];
  }
  if (!out.length)
    for (const b of snap.bindings) {
      add(
        samples[b.role].find((e) => e.phase === "event"),
        roles[b.role][0],
        b.clock.domain + " / " + b.clock.source,
      );
    }
  $("order").textContent = comparable ? "相对时间" : "按通道";
  for (const { e, title, detail } of out) {
    const item = button(
      "",
      () => {
        selectRecord(e);
        if (matchMedia("(max-width:960px)").matches)
          $("selection").scrollIntoView({ block: "center" });
      },
      "event " + e.role,
    );
    item.dataset.ref = e.evidence_id;
    item.title = detail;
    item.append(
      node("i", "dot"),
      node("div", "", node("b", "", title), node("small", "", detail)),
      node("span", "mono", comparable ? relative(e) : "#" + e.sample.ordinal),
    );
    $("events").append(item);
  }
  if (!out.length)
    $("events").append(node("p", "empty", "没有可定位的记录，请核对清单与录制窗口。"));
  return out.find((o) => o.e.role === "output")?.e ?? out[0]?.e ?? records[0];
}
function rawRecord(e) {
  const command =
    "nav2-triage locate <manifest.json> " + e.evidence_id + " --run-id " + snap.run_id + " --json";
  const copy = button(
    "复制命令",
    async () => {
      try {
        await navigator.clipboard.writeText(command);
        copy.textContent = "已复制";
      } catch {
        copy.textContent = "请手动复制下方命令";
      }
    },
    "btn",
    "copy",
  );
  dialog(
    "记录详情 · " + roles[e.role][0] + " #" + e.sample.ordinal,
    node("div", "tools", node("b", "", "MCAP 回查"), copy),
    node("p", "", "将 <manifest.json> 替换为本地清单路径后执行。"),
    node("pre", "", command),
    node("h3", "", "规范化证据 · JSON"),
    pretty(e),
  );
}
function drawSelection(e) {
  const rows = samples[e.role],
    n = rows.indexOf(e);
  const prevButton = button("上一条", () => moveRecord(-1), "btn", "left");
  const nextButton = button("下一条", () => moveRecord(1));
  nextButton.append(icon("right"));
  prevButton.disabled = n === 0;
  nextButton.disabled = n === rows.length - 1;
  const src = e.sample;
  const pos = comparable ? relative(e) : e.clock.source;
  const title = heading("选中记录", "focus");
  title.append(node("span", "tag", roles[e.role][0]), node("span", "mono", pos));
  const calls = trace.receipts.filter((r) => r.result.evidence_ids.includes(e.evidence_id));
  const buttons = node(
    "div",
    "tools",
    prevButton,
    nextButton,
    button("记录详情", () => rawRecord(e), "btn primary", "code"),
  );
  const data = node(
    "div",
    "record",
    pair("话题", e.topic),
    pair("通道 / 序号", src.channel_id + " / #" + src.ordinal),
    pair("记录时间 (ns)", src.log_ns),
    pair("消息头时间 (ns)", src.header_ns),
    pair("采样摘要", summary(e)),
  );
  const links = node("div", "links", node("span", "", "回执引用"));
  if (!calls.length) links.append("未被工具直接引用");
  for (const r of calls)
    links.append(
      button(
        toolNames[r.tool] ?? r.tool,
        () => {
          view("agent");
          const detail = $(r.call_id);
          detail.open = true;
          detail.scrollIntoView({ block: "center" });
        },
        "ref",
        "branch",
      ),
    );
  if (src.quality_flags.length) links.append(node("span", "", src.quality_flags.join(" · ")));
  $("selection").replaceChildren(node("div", "heading", title, buttons), data, links);
}
function selectRecord(e, jump = false) {
  if (!e) {
    $("selection").replaceChildren(node("p", "empty", "本次调查没有可解码的已映射记录。"));
    return;
  }
  state.selected = e;
  if (e.phase === "history") $("history").checked = true;
  if (stamp(e) < state.from || stamp(e) >= state.to) resetRange();
  all(".event").forEach((b) =>
    b.setAttribute("aria-pressed", String(e.evidence_id === b.dataset.ref)),
  );
  drawSelection(e);
  if (jump) {
    view("overview");
    $("chart").focus({ preventScroll: true });
    $("overview").scrollIntoView({ block: "start" });
  } else drawSignals();
}

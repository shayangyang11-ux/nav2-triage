export const titles: Record<string, string> = {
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
export const words: Record<string, string> = {
  monitor_configuration_unverified: "当前配置无法支持对该监测事件的归因。",
  capture_monitor_parameters:
    "补采事发版本的监测器参数快照，核对节点全名和命名空间。",
  reconcile_monitor_parameters:
    "核对运行时参数、启动重映射与录制时段，确认配置来自同一部署。",
  source_attribution_unverified: "当前扫描不足以确定是哪一个观测源触发停车。",
  capture_enabled_sources: "补录每个启用源的接收时间、状态和变换查询结果。",
  check_navigation_capability_and_recording:
    "请确认导航能力声明，并检查目标状态话题是否映射、录制且可解码。",
  check_monitor_and_scan_capabilities:
    "请核对障碍检测和激光扫描能力，补充监测状态及扫描记录。",
  collect_independent_odometry:
    "请提供基于传感器的里程计，确认反馈来源后再判断停车。",
  check_command_mapping_and_kinematics:
    "请核对底盘配置、速度分量、转角单位和控制器接口。",
  recording_loss_not_excluded: "此处只定位录制中的断流，仍可能存在录制丢包。",
  check_publisher_and_recording:
    "对照发布端日志、订阅 QoS 与录制丢包统计，核实断流位置。",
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
  tf_failure_or_other_source_not_excluded:
    "尚未排除 TF 变换失败或其他观测源异常。",
  record_time_is_not_monitor_execution_time:
    "录制时间不能代表监测器的实际执行时间。",
  check_tf_and_enabled_sources: "核查 TF 变换及监测器启用的观测源。",
  verify_sensor_clock_and_transport: "核对传感器时钟和消息传输延迟。",
  physical_obstacle_not_independently_verified:
    "未独立验证现场是否存在实体障碍物。",
  verify_recording_clocks_and_sequence:
    "核对各通道的时钟域、记录来源与写入顺序。",
  capture_continuous_odometry_before_and_after_stop:
    "补采覆盖停车前后的连续里程计数据。",
  odometry_only: "只依据里程计反馈判断运动状态。",
  check_goal_uuid_and_action_transitions: "核查目标 UUID 和动作状态转换。",
  check_monitor_transition_order: "核查监测器状态切换顺序。",
  correlate_goal_monitor_and_motion: "对齐目标、监测器和运动信号。",
  verify_command_to_odometry_delay: "核查指令到里程计反馈的延迟。",
  temporal_association_only: "仅确认时间关联。",
  check_stage_timestamps_and_controller_events: "核查各级时间戳与控制器事件。",
  verify_monitor_routing_and_timing: "核查监测器路由和执行时序。",
  invalid_source_is_not_a_sensor_diagnosis:
    "无效源提示无法单独证明传感器故障。",
  verify_source_timeout_and_scan_history: "核对观测源超时设置和扫描历史。",
  verify_polygon_source_and_timestamps: "核对保护区域的观测源和时间戳。",
  confirm_polygon_configuration_and_scan: "确认保护区域配置与扫描数据。",
  no_causal_attribution: "信号分歧只表明变化位置，原因尚未确认。",
  collect_module_state_at_boundary: "补采边界两侧模块的运行状态。",
};

export const roles: Record<string, string> = {
  upstream: "上游指令",
  smoothed: "平滑指令",
  arbiter: "仲裁输出",
  output: "底盘输出",
  odometry: "里程计",
  observation: "激光扫描",
  monitor: "碰撞监测",
  rosout: "节点日志",
  tf: "动态变换",
  tf_static: "静态变换",
  navigation: "导航目标",
};
export const stateNames: Record<string, string> = {
  collect: "待补采",
  review: "待复核",
  closed: "已结案",
  investigate: "待调查",
  completed: "调查完成",
  queued: "等待执行",
  preflight: "资料预检",
  running: "调查中",
  interrupted: "待恢复",
  cancelled: "已取消",
  failed: "执行失败",
  idle: "待调查",
  open: "调查中",
};
export const tools: Record<string, string> = {
  inspect_recording: "核对录制覆盖",
  inspect_clock: "检查时钟一致性",
  trace_velocity_chain: "追踪速度链",
  inspect_observation: "核查传感器与保护事件",
  inspect_navigation: "查询导航目标",
  inspect_tf_chain: "重建时序变换链",
  inspect_tf_log: "核查 TF 日志",
  inspect_configuration: "核对部署参数",
};
export function date(utc: string) {
  return new Date(utc)
    .toLocaleString("zh-CN", {
      hour12: false,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    })
    .replaceAll("/", "-");
}
export function ms(ns: string) {
  const n = BigInt(ns);
  return (
    (n / 1000000n).toString() +
    ("." + String(n % 1000000n).padStart(6, "0"))
      .replace(/0+$/, "")
      .replace(/\.$/, "")
  );
}
export const short = (s: string) => s.slice(0, 8).toUpperCase();
export const cid = (s: string) => "NT-" + short(s);
export const size = (n: number) =>
  n >= 1048576
    ? (n / 1048576).toFixed(1) + " MiB"
    : (n / 1024).toFixed(1) + " KiB";

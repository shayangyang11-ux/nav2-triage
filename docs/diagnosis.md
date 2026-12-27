# D01 · 单次停车诊断

`nav2-triage diagnose <manifest.json> --json` 从本地录制创建一次独立预检并执行规则，输出[诊断契约](../contracts/v1/diagnosis.schema.json)。不访问网络、模型、真机或 ROS 服务。支持单台[已配置运动接口的机器人](motion.md)、已声明的[有序控制链](control-chains.md)、一次从运动到持续静止的事件和一个被监测的激光源。仅在自建合成数据上验证，不能据此修改现场安全策略。

## 复现与回查

按[项目首页](../README.md)完成安装。在项目根目录执行以下命令，去掉 `--json` 可查看文本摘要。

~~~sh
uv run --locked nav2-triage diagnose examples/incidents/protection.json --json
uv run --locked nav2-triage diagnose examples/incidents/stale.json --json
uv run --locked nav2-triage diagnose examples/incidents/uncertain.json --json
~~~

| 输入 | 可核对的结果 |
|---|---|
| [protection](../examples/incidents/protection.json) | [预期保护](../examples/incidents/protection.diagnosis.json)。监测器记录时刻 1.995 s，最新扫描的消息头为 1.960 s，扫描年龄 35 ms |
| [stale](../examples/incidents/stale.json) | [观测过期得到支持](../examples/incidents/stale.diagnosis.json)。同一时刻最新扫描的消息头停在 1.410 s，扫描年龄 585 ms。超时为 500 ms，另留 50 ms 的时间容差 |
| [uncertain](../examples/incidents/uncertain.json) | [时序不明](../examples/incidents/uncertain.diagnosis.json)。与 protection 共用同一份录制，监测器声明使用不同的时钟域和来源。保留引用，停止计算时差 |

用同一份清单、结果中的 run_id 以及 velocity_chain、navigation 或 observation 内的 evidence_ids 调用 [locate](preflight.md)。每次重新运行 diagnose 会生成新的运行 ID。仓库内预期结果使用固定 ID 以便复核。运行完成退出 0，证据不足时也可以正常完成。错误退出码沿用[检查命令](inspection.md)。

## 准备部署信息

先确认 [topics 与 role_clocks](preflight.md)。速度链按 upstream → smoothed → output 解释，odometry 代表底盘反馈。需由部署者核实命名空间、仲裁器和监测器接线。导航使用 [GoalStatusArray](https://github.com/ros2/rcl_interfaces/blob/jazzy/action_msgs/msg/GoalStatusArray.msg)，监测器使用 [CollisionMonitorState](https://github.com/ros-navigation/navigation2/blob/jazzy/nav2_msgs/msg/CollisionMonitorState.msg)，观测使用 LaserScan。

可选的 deployment 对象示例如下。请依据事发时生效的配置填写。系统只校验 parameters 文件路径，尚不解析 ROS 参数文件。

~~~json
{
  "deployment": {
    "config_id": "synthetic-v1",
    "source_timeout_ns": "500000000",
    "stop_polygons": ["FrontStop"]
  }
}
~~~

- config_id 标识配置快照。可选 goal_id 为 32 位小写十六进制 UUID。多个活动目标仍视为歧义。
- stop_polygons 只填已确认配置为 STOP 的区域名。保留名 invalid source 不可填入。没有已核对的区域名称时，无法升级为已配置的正常保护。
- source_timeout_ns 使用对应激光源的有效超时值，单位为纳秒。省略表示未知，"0" 表示禁用。只有确认消息头与记录时间同源时才为 observation 开启 header_on_log_clock。跨机录制无法证实时应设为 unknown。
- 所有声明随规范化清单计入输入摘要。修改声明会使原引用失配。工具无法独立验证操作员填写的配置是否在事发时生效。

## d01/1.2 判据与限制

1.2 从部署清单读取信号顺序。只定位相邻的已声明环节。保护停车判据检查最终输出之前的相邻指令。旧清单保留默认平滑环节。

1.1 新增录制尾部断流的定位。1.0 报告仍按原判据复核。不同版本不得继续同一调查或配对比较。升级后需要重新预览云端授权摘要。

上游或平滑指令在窗口内至少有三条连续运动样本，覆盖至少 200 ms。开头和内部无超限间隔，末尾缺口超过 150 ms。相邻下游在最后一条指令之后仍有运动样本，随后在距该指令超过 150 ms 且不超过 250 ms 时进入持续静止。其余信号须支持相同的停车顺序，目标仍在执行且无冲突保护信号。满足这些条件时可标记 command_stream_gap，原始通道仍显示 incomplete，保留录制丢包的可能。整条通道缺失时仍要求补采。

[规则配置](../src/nav2_triage/domain/verdict.py)随每份报告输出。下表为针对合成样例设定的工程初值，尚无实机标定。

| 项目 | 初值与使用方式 |
|---|---|
| 静止 | 平面线速度模长 ≤ 0.01 m/s 且角速度绝对值 ≤ 0.02 rad/s。超过角速度阈值的原地旋转算作运动 |
| 持续时间 | 静止段首末记录至少相隔 200 ms，之前需有相邻运动样本，持续至窗口末。短暂停顿、恢复运动或起始状态不明时保留判断 |
| 记录覆盖 | 各速度通道的相邻间隔和首尾未覆盖时间均不超过 150 ms。未发布指令不会被填零 |
| 时间对齐 | 监测器事件与停车指令允许相差 50 ms。下游停车相对上游允许提前 50 ms 或滞后 250 ms |
| 目标状态 | 在锚点之前最多查 1 s，之后最多 50 ms。成功或取消必须观察到同一 UUID 从执行到终态的变化，终态时间距停车锚点不超过 50 ms |
| 观测年龄 | 以监测器记录时刻为参考，缺少监测器时取指令停止时刻或里程计停止时刻。只使用严格早于参考时刻的最新录制扫描。年龄为参考时刻减去消息头时间。距超时阈值 50 ms 以内不判断新鲜度 |

[Nav2 Jazzy 的监测器实现](https://github.com/ros-navigation/navigation2/blob/jazzy/nav2_collision_monitor/src/collision_monitor_node.cpp)区分停车区域和无效观测源。[激光源实现](https://github.com/ros-navigation/navigation2/blob/jazzy/nav2_collision_monitor/src/scan.cpp)可能因尚无数据、时间校验失败或变换失败而无法提供观测。[超时判断](https://github.com/ros-navigation/navigation2/blob/jazzy/nav2_collision_monitor/src/source.cpp)使用节点当前时间。这里用录制时间近似判断，包含传输和调度误差。

| decision.verdict | 解释 |
|---|---|
| no_stop_observed | 连续的里程计反馈在窗口内保持运动。结论只涉及录制到的反馈 |
| expected_stop | 明确的目标完成或取消且指令链和反馈一致，或目标执行中出现已配置的区域停车并伴随新鲜有效扫描。未通过 TF 和区域几何独立重建障碍物 |
| boundary_localized | 相邻环节可定位到持续运动与停止的分界。单独的 invalid source 仅支持监测器触发，不能指定故障传感器 |
| mechanism_supported | 指令变化与监测器 invalid source 对齐，独立扫描记录持续到达，但消息头时间已过期。需覆盖超时周期且无明显采样断档。仍需检查 TF、其他启用源和传输过程 |
| inconclusive | 时钟不可比、关键链路缺失、目标歧义、时序不一致或证据冲突。按 next_steps 补采 |

## 样例来源

[生成脚本](../scripts/make_incidents.py)直接生成 ROS 2 CDR 消息，写入两份 MCAP 和三份清单。数据完全合成，未运行真实 Nav2 节点或仿真器。以下命令会重写样例和导出的契约，变更后应审阅差异。

~~~sh
uv run --locked python scripts/make_incidents.py
uv run --locked python scripts/export_contracts.py
uv run --locked pytest -q
~~~

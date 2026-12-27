# NT-016-A · 从停车证据到离线修复建议

本轮只处理一个具体问题。监测器因来源无效而停车，扫描仍在到达，帧头时间却连续重复。是否值得优先验证上游时间戳传递？`launch-trace --advice` 使用本地规则 `d01_stamp_review/v1`，复用 NT-015 的配置核查和 NT-014 的时序对照。无需模型、ROS 环境或联网。

## 复跑四种决策

在项目根目录运行。第一次使用新的示例目录，旧版示例缺少双源分支。命令只在新目录创建演示仓库，分析阶段按提交读文件，HTML 不覆盖已有文件。

~~~sh
python scripts/make_project_example.py runs/advice-01
nav2-triage launch-trace examples/configuration/single.json runs/advice-01 --revision overrides --launch launch/monitor.launch.xml --runtime examples/configuration/runtime/xml-readback.json --advice --html runs/candidate.html
nav2-triage launch-trace examples/configuration/single.json runs/advice-01 --revision overrides --launch launch/monitor.launch.xml --runtime examples/configuration/runtime/py-readback.json --advice --html runs/hold.html
nav2-triage launch-trace examples/configuration/multiple.json runs/advice-01 --revision multisource --launch launch/monitor.launch.xml --advice --html runs/collect.html
nav2-triage launch-trace examples/configuration/protection.json runs/advice-01 --revision overrides --launch launch/monitor.launch.xml --advice --html runs/protection.html
~~~

| 结果 | 示例依据 | 工程师获得的操作建议 |
|---|---|---|
| `offline_candidate` | 单一超时源 front，时序对照可解释过期 | 对齐驱动原始采集时间和消息头。若确认批次缓存复用，离线验证逐帧传递原始采集时间，保留 500 ms 阈值 |
| `hold_protection` | 同一提交中选用 XML 声明与 Python 入口读数，前雷达阈值从 500 ms 变为 800 ms | 优先核查监测源、超时和停车区域。查明启动入口与后续参数修改 |
| `request_evidence` | 同一段录制中，工单和工程均声明 front 与 rear 两个超时源 | 补录两路数据和分源日志。单凭前雷达过期无法定位触发源 |
| `no_change` | 监测器报告 FrontStop，工单配置支持保护停车 | 保留保护逻辑。录制没有独立证明实物障碍存在 |

## 如何复核 585 ms 与 85 ms

示例事件记录在 1995 ms。最后一帧到达于 1980 ms，帧头为 1410 ms。到达间隔仅 15 ms，扫描年龄却达到 585 ms。记录中连续 6 帧使用相同帧头，首帧在 1480 ms 到达。若后续每帧都按首帧的 70 ms 延迟推进采集时间，事件处的扫描年龄将为 15 + 70 = 85 ms。这个数只代表假设下的计算结果。原始采集时间、实际执行时刻和重发原因仍需核查。不得用当前时间替代旧帧的采集时间。

只使用监测事件前的观测。检查事发节点配置、时钟、帧坐标系、严格到达顺序、重复段之前的不同时间戳及最近三帧。时钟回跳、跨度超出预算、断流、关联的变换错误日志或对照后仍然超时都会阻止该候选。对照最多使用 4096 帧，沿用已有时序输入的窗口与字节限制。日志中没有报错不能排除 TF 故障。

报告保留原始事件和选定帧的证据 ID。用同一清单、报告中的运行 ID 和证据 ID 执行 `nav2-triage locate 清单路径 证据ID --run-id 运行ID --json` 可重读定位。加 `--json` 导出[建议契约](../contracts/v1/repair-advice.schema.json)。`basis` 是这次重算的启动或读回报告，`event_check` 是事件时刻的计算依据，`needs` 是待核实项目。仅离线候选含 `proposal`。验收项属于后续实验要求，本命令不会运行仿真。

## 使用边界

- 入口始终从本地清单、录制和固定 Git 提交重算，不接收外部建议作为操作授权。只读一次 MCAP。报告中包含本地路径片段、设备与话题信息，分享前检查。
- 现场证据与离线试验资格分别判断。缺少同步读回或部署身份时仍可研究录制中的现象，不能声称已确认实际车端故障。传入的运行时读数与启动声明有差异时优先复核。时基条件见[读回核查](configuration.md#对照运行时读数)。
- 命令保留原有复核退出码。0 表示没有待复核项，1 表示有建议、待补证或原有配置核查项，2 表示输入不适用，3 表示执行失败。即使建议为 `no_change`，其他配置差异也可能触发 1。
- 本阶段没有自动改码、模型调用、部署或设备控制。需要核对发布位置时可继续做[源码修改规划](repair-plan.md)。

# NT-014-C2 · 复跑与仿真录制复核

当前交付包括时间模型复跑、外部实验计划和 ROS 2 MCAP 录制检查。Windows 免安装包内的 `start-regression.cmd` 和 `start-simulation-review.cmd` 分别演示两条路径。启动器不会连接设备、启动 ROS、发布控制命令或安装依赖。报告保存在各自的新目录下。

## 复跑一份已有报告

```shell
nav2-triage experiment regress examples/regression/scans.json --baseline examples/regression/dev27.json --prior examples/regression/dev28-report.json -o runs/rerun-01
```

开发环境可在命令前加 `uv run --locked`。复跑时将 `--prior` 换成另一位开发者交付的 `report.json`。保留经过审查的用例和基线。命令先核对来源报告是否通过、基线和用例指纹、用例顺序、目标、预期值和实测值，再从输入重新运行四路实验。来源报告不能替代基线或用作执行程序。记录模式不能同时使用 `--prior`。

`report.json` 的 `reproduction` 记录前一报告的规范化摘要、构建版本、执行引擎、本次执行 ID 和环境差异。跨环境允许引擎不同，所有数值仍然要符合相同基线。规范化摘要采用模型 JSON 对象按键排序、无空白、ASCII 编码的 SHA-256。文件摘要、版本和自述环境均不能证明作者身份。独立验收还需另一位开发者在干净环境保留构建来源、操作者、两份报告和退出码。

## 导出实验计划和读取录制

```shell
nav2-triage experiment simulation-plan examples/regression/scans.json -o runs/plan-01
nav2-triage experiment simulation-review examples/regression/scans.json examples/regression/simulation/captures.json -o runs/review-01
```

第一条命令生成 `plan.json`，为每个恢复用例导出四组时序和两个检查时刻。第二条命令从用例重新计算计划，核对采集索引并读取 MCAP。结果见 `review.json` 和 `index.html`。加 `--json` 可从标准输出获取复核报告。

| 分组 | 扫描输入 | 两个检查点的期望 |
|---|---|---|
| original | 原始重复时间戳 | 无效源停车 |
| candidate | 仅修正副本中重复的时间戳 | 输出与非零输入一致 |
| normal | 每个采样点均有新扫描 | 输出与非零输入一致 |
| blackout | 仅起点一条扫描 | 仍执行无效源停车 |

## 外部录制接口

本版采用锁步仿真时钟，适用于可控制步进并记录精确仿真时间的实验台。不要直接套用普通异步实车日志。各文件的格式见包内 `contracts/v1/scan-bench.schema.json`、`scan-captures.schema.json` 和 `scan-review.schema.json`。

1. 使用同一套软件、参数和场景运行每个用例的四组输入。按计划的 `timing.scans` 提供到达和消息时间戳。所有时刻以十进制纳秒字符串表示。可统一加非负偏移 `shift_ns`。窗口左闭右开，保留计划起点之前的扫描历史。
2. 以 `examples/regression/simulation/captures.json` 为索引示例。外部实验声明 `origin=external_simulation`，写入仿真器和 Nav2 版本、运行环境清单 SHA-256、计划规范化摘要及实际源超时。索引顺序跟随计划。每组对应同目录一份独立 MCAP，单文件最多 16 MiB。记录文件字节的 SHA-256。保留环境清单供人工核对。
3. 显式映射四个不同的话题。扫描为 LaserScan，输入和输出采用平台支持的 Twist 或 TwistStamped，监测器为 CollisionMonitorState。消息记录时间和扫描头要使用同一仿真时钟。每次扫描至少包含一个有效距离。
4. 每个指定时刻必须各有一条输入和输出，且同一用例各组均使用相同的非零平面速度指令。记录截至该时刻最后的明确监测器状态。停车需动作 1、原因 `invalid source`、零输出，并且监测器事件发生时扫描已经超时。继续运动需动作 0 和完整转发。检查点取末尾倒数第三和第二个网格时刻，无法区分保护与恢复的窗口会被拒绝。
5. 退出码 0 表示录制符合预期，1 表示恢复或保护失败，2 表示输入或证据无效，3 表示运行或文件错误，4 表示未复现或缺少有效检查点。检查点详情提供纳秒时间、年龄、平面速度、监测器状态及从零开始的通道内序号。

## 证据边界

仓库内八份录制由 `python -m scripts.make_simulation_examples` 生成，写入预设的合成输出，仅验证记录读取、分组和判定流程。用例对照改变的是扫描输入。复核限于指定时刻，未验证全程轨迹、实际运行环境和固件。独立开发者复跑、Gazebo 隔离执行、真实 Nav2 原版与候选代码对照及实车验收仍为单独事项。

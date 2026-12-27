# Nav2 Triage · Windows x64 免安装演示

解压整个 ZIP 到本地可写短路径，例如 `C:\Nav2Trial`。使用 Windows x64 和本机浏览器。离线演示的运行时已内置，无需管理员权限、联网、Python、uv、ROS、Node 或模型密钥。不要从压缩包预览窗口直接启动。请使用可信来源的安装包。

| 双击入口 | 用途 | 数据位置 |
|---|---|---|
| `start-navigation-lab.cmd` | [Agent 规划](navigation-planner.md)与[双轮导航实验台](navigation-campaign.md)，需 WSL Jazzy | navigation-lab-dev33，默认端口 8768 |
| `start-navigation.cmd` | [单轮走廊导航](navigation-bench.md)，需 WSL Jazzy | 终端显示的结果目录 |
| `start-jazzy-bench.cmd` | 可选的真实 Nav2 与 Gazebo 实验，另需 [WSL Jazzy 环境](jazzy-bench.md) | 终端显示的实验目录及 index.html |
| `start-simulation-review.cmd` | 导出计划并检查 8 份合成 MCAP | `runs/simulation-…/review/index.html` |
| `start-regression.cmd` | 对照 dev27 重跑六个离线时间模型场景 | `runs/regression-…/index.html` 和 JSON、JUnit |
| `start-demo.cmd` | 首次生成两版合成工单，后续保留操作记录 | `demo-workspace`，默认端口 8766 |
| `start-experiment-demo.cmd` | 新建独立合成工单并打开本地实验服务 | `runs/lab-…`，端口 8767 |
| `start-workbench.cmd` | 新建或继续自己的工作区 | `workbench.sqlite` 及其 .assets 目录，默认端口 8765 |
| `check-workbench.cmd` | 用临时工作区复跑故障演练 | `runs/check-…/acceptance.json` |
| `start-field-demo.cmd` | 回放合成采集包，核对现场验收阻断项 | `runs/field-…/incident.html` 和 `site-review.html` |

保留终端，打开打印的本机网址，输入一次性启动码。关闭服务用 Ctrl+C。演示数据与自己的工作区分开。要重置演示，可将整个包解压到新目录。

## 三分钟演示

要体验实验工作台，双击 `start-experiment-demo.cmd`。打开终端打印的本机网址，输入一次性启动码，进入 A03 工单的「实验验证」。先查看已完成的 10 ms 实验，再点「新建实验」，选择 20 ms，核对计划后依次点「批准并入队」「启动实验」。两个步长分别检查 81 和 41 个时间点。再次双击会生成新的演示工作区。重新查看之前的实验时，请用原目录的 workbench.sqlite 启动服务。

双击 start-field-demo.cmd，在终端提示的目录中打开三份 HTML。合成回放预期显示待补证，详见[现场验收说明](site-acceptance.md)。新增的实验图 experiment.html 对照录制到达时间和消息时间戳，详见[实验执行说明](experiments.md)。
dev23 会先用合成时间点自检 Windows 进程限额。查看 experiment-environment.json 和 experiment-brief.json 可核对执行环境和 Agent 工具摘要。

1. 双击 `start-demo.cmd`，进入 AMR-01 工单。机器人执行导航时突然停车。检查底盘输出归零的 2000 ms 采样和里程计静止的 2100 ms 采样。
2. 进入「版本对照」。左侧 V1 的节点日志位于 1992 ms。右侧 V2 增加动态与静态变换及配置，可按 1985 ms 的配置查询重建变换。两次录制不同，不能把游标同步当作同一时刻的证据。
3. 在「人工复核」检查 V1 的五项补采要求。录制中可计算变换，仍缺节点实际收到数据和查询返回值的证据。可带证据提出异议，或注明范围后结案，再填理由重开。结案保留原始判断。

包内的 `docs/acceptance.md` 说明各项故障演练。构建时验收记录位于 `validation/acceptance.json`，组件清单位于 `components.json`。

包中的 SHA256SUMS 覆盖初始交付文件，可检查文件完整性，不提供发布者身份认证。合成案例仅验证流程。现场数据不应写入准备转交给他人的目录。

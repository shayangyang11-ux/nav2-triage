# 从一份 ROS 2 MCAP 开始调查

收到的是 ROS 2 SQLite 单文件时，先看 [DB3 指令与里程计复核](motion-review.md)。

现场同事发来一份录制，想知道机器人为什么停下。先看录制里有没有上游指令、底盘最终指令和运动反馈，再判断是否值得继续分析。以下命令在 dev70 源码环境中运行，无需 ROS、车辆、模型密钥或联网。已安装项目后可直接使用 `nav2-triage`。

## 先盘点

~~~sh
nav2-triage intake robot.mcap
~~~

每行给出通道编号、话题、消息类型、窗口内和全文件消息数，以及按类型匹配的候选角色。类型相同的 Twist 消息可能来自多个节点。即便只找到一个通道，也要核实发布者、设备和控制顺序。首条消息可解码只说明抽样通过。

如果只收到一路速度和里程计，无法判断这一路记录的是保护前还是保护后的指令。先检查是否使用自定义消息，再核实上游和输出两路是否都录到了。只有里程计、IMU 和目标位姿时，同样无法判定哪一级改变了指令。未指定设备时 `gaps` 仅提示按内置类型缺少的最小证据，不能证明现场发布者故障。

## 带设备配置复核

以下使用仓库合成录制。将样例复制到空目录，避免改动仓库示例。PowerShell 中运行以下命令。

~~~powershell
New-Item -ItemType Directory runs/intake-demo
Copy-Item examples/incidents/stale.mcap runs/intake-demo/robot.mcap
$reviewArgs = @('intake','runs/intake-demo/robot.mcap','--target','examples/collector/target.json','--clock','simulation')
$review = nav2-triage @reviewArgs --json | ConvertFrom-Json
$review | Select-Object status, window, blockers, notes, review_sha256
$review.compatibility.stages | Format-Table role, binding, state
$review.gaps
~~~

本例应看到上游与平滑器仍输出运动指令，最终指令和里程计均转为停止。配置里的 rosout 只作背景信息。仅凭这些记录还不能区分正常保护与异常停车。

真实工单请替换为事发设备的 [capture-target/v1 配置](../examples/collector/target.json)。核实底盘运动模型、里程计来源与控制链中各级话题。来自不同设备的同类型消息不能混用。可声明[厂商命令字段和单位](../examples/motion/vendor.json)中的 motion 配置。录制时钟由操作者确认，使用 `--clock system` 或 `--clock simulation`。不会自动声明消息头与录制时钟同步，也不会填入保护阈值、目标 ID 或部署版本。

默认使用整份录制，从最早记录到最晚记录后 1 ns。长录制或多次停车请同时提供 `--start-ns` 和 `--end-ns`，按录制时间选取含停车前运动和停车后静止的一段，包含起点、不含终点。窗口不能越出文件范围。映射消息超过 10,000 条时缩小窗口。可用 `--incident-id` 指定现场工单编号。

## 确认后保存

确认上一步的角色、时间窗和提示后，再执行下面的命令。保留预览时的参数与摘要。

~~~powershell
nav2-triage @reviewArgs --save runs/intake-demo/job.json --confirm $review.review_sha256
nav2-triage preflight runs/intake-demo/job.json
nav2-triage investigate runs/intake-demo/job.json
~~~

| 状态 | 处理方式 |
|---|---|
| inventory | 仅盘点，提供设备配置后再检查 |
| blocked | 暂停保存，先处理 blockers 和 gaps。检查时钟、缺失通道、重复话题或类型冲突 |
| review | 核实 notes 所列的覆盖限制。确认后可保存，调查仍可能需要补采 |
| ready | 当前接入检查通过，可以确认保存，不代表已知停车原因 |

仅预览时，退出码 0 表示命令执行成功。脚本应检查 JSON 中的 status 和 review_sha256。确认时重新扫描并核对输入摘要，修改配置、事件窗口、工单编号或录制内容后需要重新预览。只允许在录制旁新建 JSON 文件。后续读取会校验清单中的 expected_recording_sha256，同名录制被替换后拒绝继续。摘要用于核对内容，无法认证数据提供方。

这里生成的是本地调查清单。它没有采集器签收记录，也不会自动创建工作台数据库工单。已有采集包请走[采集包导入](capture-import.md)。ROS 2 DB3 的传感器时序检查见[离线预检](edge-preflight.md)。接入命令不接受 ROS 1 bag。报告包含话题名和摘要，分享前请核对现场标识。

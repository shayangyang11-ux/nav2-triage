# EA-007 端侧样本复核与模型准入

目标是让工程师查清换模型以后，哪些扫描异常能更早被发现，哪些正常片段会新增误报。所有步骤在工作站本地完成。设备继续使用原来的模型和规则，工单调查结论保持独立。

## 离线试用

从工程根目录运行。只需要现有 Python 环境，无需车辆、ROS、Docker 或云模型。

~~~sh
uv run --locked python -m scripts.edge_dataset evaluate --demo --output runs/review-demo
uv run --locked python -m scripts.edge_dataset evaluate --demo --output runs/review-demo --verify
~~~

打开 `runs/review-demo/index.html`。随仓库提供一组两段仿真，冻结与断流的标签来自注入计划。可以用多个 `--campaign DIR` 代替 `--demo` 指定自己完成的 NT-014 仿真目录。重复的录制或等价的双轨时序会被拒绝。仿真标签只参与当次评测，不能在复核页修改。

## 从设备工单积累样本

1. 按[设备接入](edge-device.md)生成并保留 station 目录和采集时保存的独立摘要。也可以执行下方的演示命令，使用输出中的 `edge_sha256` 代替 `EDGE_DIGEST`。命令默认按实验室来源处理。

~~~sh
uv run --locked python -m scripts.edge_station --demo --output runs/station-lab
uv run --locked python -m scripts.edge_dataset add --station runs/station-lab --edge-sha256 EDGE_DIGEST --library runs/samples.sqlite
uv run --locked python -m scripts.edge_dataset evaluate --library runs/samples.sqlite --demo --output runs/review-01
~~~

2. 打开 `runs/review-01/index.html` 的复核队列。首次标注时可将单独的 `review-*.html` 发给授权复核人，页面只呈现相对时序、样本摘要和上一版摘要。使用现场日志、独立时钟记录或受控实验记录核对起止时间。拖选或填写毫秒区间，必要时放大。冻结指扫描持续到达但有效时间戳持续重复，断流指预期到达的扫描缺失。区间左闭右开，按时间排序，不能重叠。最多 128 段。整段确认无异常选「确认正常」，证据不足选「待核实」。请使用代号和可追溯的独立证据编号，避免填写个人信息。

3. 下载 JSON，以下用 `REVIEW_FILE` 表示其路径。每次导入都追加一个完整版本。如果有人先提交了同一条录制，请重新生成页面后再复核。每次评测使用新输出目录。

~~~sh
uv run --locked python -m scripts.edge_dataset review --library runs/samples.sqlite --file REVIEW_FILE
uv run --locked python -m scripts.edge_dataset evaluate --library runs/samples.sqlite --demo --output runs/review-02
uv run --locked python -m scripts.edge_dataset evaluate --library runs/samples.sqlite --demo --output runs/review-02 --verify
~~~

4. 核对 `evaluation.json` 的样本快照、模型摘要、每个事件的延迟、每次误报的类别与时间。未标注、待核实或质量受限的片段不参与评分。标注修订后，旧报告和最新样本库之间的差异会导致校验失败。需要长期复现时，在关闭写入后归档该次数据库副本、原始工单、仿真目录、输出和代码版本。数据库及页面只应存放在可信目录，避免提交到公开仓库。

## 数据边界

- 实车导入需要显式选择 `--origin field`。仅接受 ROS 2 采集，拒绝离线回放和已知的 Jazzy 测试夹具。设备身份和现场来源仍需要采集人员确认，同一台设备须固定使用同一代号。来源声明和复核人代号没有远程认证能力。
- 入库前复核工单、侧录摘要、归档和 MCAP 录制。按任务角色读取 LaserScan 和 Odometry，不依赖厂家或固定话题名。保留扫描到达时间、扫描头时间戳、里程计到达时间和证据引用。SQLite 不复制传感器载荷，也不使用车端告警作为标签。
- 横轴为 MCAP 首条消息起算的相对毫秒数，终点为末条消息所在毫秒加一。仿真使用相对任务时钟。回放测得的是检测延迟，无法代表板端执行耗时。拒绝记录时钟倒退、缺失任一轨道或超过一小时、15 万帧扫描、30 万条里程计的样本。片段不完整、缺少质量报告、触发式截窗、已报告丢包或 QoS 不兼容、无效扫描时间戳都会限制计分。
- 原始录制和去除时钟平移后的时序指纹用于去重。重新采样、剪裁及更换设备代号仍可能破坏独立性，复核时须检查采集台账。摘要能发现意外变化，无法防止有权限的操作者改写整个库。

## 初筛策略 edge-admission/v1

按录制分别重置规则与两版模型的状态，100 ms 轮询，规则的冻结和断流阈值均为 400 ms。只把同类且落在独立区间内的首个可用告警记为命中，其余告警计为误报。中位延迟只统计命中事件。固定权重摘要，训练仅使用独立生成的合成时序。候选版将断流正样本的训练权重加倍，可用 `python -m scripts.fit_edge --candidate --output runs/candidate.json` 复现。复核库不参与拟合。

这是开发预览阶段的工程初筛策略。以下条件全部满足时才进入 `review_required`，仍由人工决定后续测试。

- 至少两个不同实车代号，每个都有单独的正常录制，并覆盖冻结、断流两类事件。
- 所有实车片段均已独立复核且质量合格，候选模型无实车漏报和误报。
- 所有计分来源逐段对照当前模型和规则，候选模型不得新增漏检、增加该段误报数或使同一事件延迟增加超过 100 ms。
- 至少一段实车相对当前模型减少误报、补回漏检或提前至少 100 ms 命中。

未达标返回 `blocked`。默认成功生成报告时进程正常退出，自动化调用可加 `--require-reviewable` 让拦截返回退出码 2。没有自动训练、自动发布或写入设备的路径。两台设备只是最低覆盖要求，后续仍需独立留出数据、长时正常录制、不同站点分布和目标板资源验收。

## 本地开发记录

同一批 6 段 Gazebo 录制含 6 次冻结和 6 次断流。三种检测器均命中 12 次且误报为 0。以下是这批录制的中位延迟，仓库内置演示只包含其中一组场景。

| 检测器 | 冻结 | 断流 |
|---|---:|---:|
| 规则 | 493 ms | 358 ms |
| 当前模型 0.1.0 | 359 ms | 458 ms |
| 候选模型 0.2.0 | 359 ms | 358 ms |

另有 1 段 Jazzy 实验室录制待独立标注。当前实车样本为 0，准入拦截。仿真结果无法证明实车收益。

# EA-009 离线采集预检

一段录制里连续几秒看不到激光扫描。是传感器没有产生消息，还是记录侧出现了空档？预检先对照相邻扫描的记录时间差和消息头时间差，再看同期里程计是否也有长空档，最后估算采集窗口能否覆盖下一帧。仅用工作站就能复查，不需要启动 ROS、连接设备或设置模型密钥。

## 复现公开实录

数据来源为 Mostafa Barah 的 [Indoor–Outdoor Synchronized Multi-Sensor Dataset for Mobile Robot Navigation and SLAM](https://doi.org/10.5281/zenodo.19894190)，2026 年发布，采用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 许可。[作者说明](https://github.com/MBarah10/indoor-outdoor-multisensor-robot-dataset)介绍了 ROSBOT PLUS、LSLIDAR M10 Plus 和轮式里程计。这里根据原始 DB3 计算新指标，未修改原始录制。数据许可独立于项目代码。仓库只包含[来源与摘要清单](../examples/edge/rosbot-plus.json)，不打包外部录制。

从上面的 Zenodo 页面下载 `indoor-outdoor-multisensor-robot-dataset.zip`，约 84 MB。也可以使用下面的命令，按实际路径替换 `source.zip`。在已经安装项目依赖的源码目录运行。

~~~sh
curl -fL --create-dirs https://zenodo.org/api/records/19894190/files/indoor-outdoor-multisensor-robot-dataset.zip/content -o runs/source.zip
uv run --locked python -m scripts.edge_preflight --public-archive runs/source.zip --output runs/preflight
uv run --locked python -m scripts.edge_preflight --public-archive runs/source.zip --output runs/preflight --verify
~~~

Windows PowerShell 使用 `curl.exe`。请把下载文件放在仓库以外，或使用被忽略的本地运行目录。脚本检查压缩包及每份 DB3 的 SHA-256，只将指定数据文件读取到临时目录，预留约 400 MB。不会执行外部数据集里的脚本。首次生成请选新目录。复核时给出原参数和 `--verify`，逐字节比较 JSON 和 HTML。

打开 `index.html`，展开每段录制的复核表。时间从该文件首条消息起算，表中编号对应 SQLite 的 `messages.id`。使用下拉菜单选「仅记录间隔」可优先查看两套时间判断不同的区间。调整事后窗口可预览下一帧落在窗外的数量。交互预览不改动文件和车端配置，固定评测结果保存在 `preflight.json`。

## 接入其他机器人

~~~sh
uv run --locked python -m scripts.edge_preflight --bag robot.db3 --scan-topic /front/scan --odom-topic /wheel/odom --window examples/collector/window-gap.json --output runs/robot-preflight
~~~

支持已关闭的单文件 ROS 2 SQLite 录制。按 CDR 消息类型查找 LaserScan 和 Odometry。各自只有一条非空候选时可以省略话题参数。候选不唯一时必须按实际部署映射选择。公开实录的室内多传感器组同时有 `/odom` 和 `/odom_combined`，清单指定 `/odom`，避免混用融合后的反馈。检查前确认两个话题属于同一设备。报告包含话题名和录制摘要，分享前请检查现场标识。

仅解析两条时序轨道的 CDR 头部，不检查完整传感器载荷。按消息行号而非时间排序，记录时间倒退时停止。拒绝活动的 SQLite 辅助文件、超过 2 GiB 的录制、超过 512 个话题、超过 200 万条消息或单轨超过 30 万帧的输入。分卷数据需要先按录制单元核对边界。原有 NT-013 工单仍使用经过验证的 MCAP 采集包。

## 实测结果

三段录制总时长约 55 分 52 秒，包含 35,063 帧扫描、68,000 条选定里程计消息。以下采用 [window-gap.json](../examples/collector/window-gap.json) 的 400 ms 断流阈值。

| 录制 | 扫描帧 | 记录间隔达到阈值 | 仅记录侧 | 两侧均达到 | 仅消息头侧 | 事后 400 ms 窗外 | 事后 1 s 窗外 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 室内基础 | 397 | 31 | 21 | 10 | 3 | 22 | 5 |
| 室内多传感器 | 262 | 35 | 18 | 17 | 2 | 25 | 7 |
| 室外 | 34,404 | 167 | 86 | 81 | 8 | 89 | 51 |
| 合计 | 35,063 | 233 | 125 | 108 | 13 | 136 | 63 |

- 室内基础组的记录间隔中位数约 0.102 ms，有效消息头正间隔中位数约 83.34 ms。直接从记录间隔推断设备频率会得到不可靠的结果。
- 室外消息 #90123 到 #90677，记录间隔约 29.126 秒，消息头间隔约 28.427 秒，期间有 553 条里程计，区间内里程计最大空档约 333 ms。值得优先检查扫描路径。证据不足以定位驱动、链路、队列或硬件根因。
- 室外末次扫描距录制结束还有 11.17 秒，没有下一帧，单列尾部空档。每段仅对有前后两帧的间隔计数。

对两套时间分别求差，不直接相减不同时间域的绝对值。缺失、无效、重复或回退的扫描时间戳不会被当成正常头间隔。每个记录空档独立假设在前帧后 400 ms 立即触发。前后记录间隔大于或等于阈值加事后窗口时，下一帧在半开窗口之外。对照可将 `--window` 换成 [window-corridor.json](../examples/collector/window-corridor.json)。实际采集只保留首个触发，另受调度、内存和磁盘影响。

## 证据边界

这些是无独立故障标注的外部录制，不能据此计算模型准确率。结果固定为 `offline_unlabelled`，不进入 EA-007 的实车准入设备数。仅室内多传感器组包含 17 条 `/cmd_vel` 消息，无法证明有完整的 Nav2 指令链和碰撞监测响应。要判断停车原因仍需任务状态、控制器到执行端的指令、保护状态、有效配置和采集质量。ARM64 资源开销及真实在线丢包仍须在目标设备测量。

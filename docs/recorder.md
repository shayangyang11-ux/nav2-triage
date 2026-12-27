# NT-013-D2 · 采集运行时

工作站离线回放和 Linux 车端订阅共用[会话逻辑](../edge/recording.py)，分别使用独立的输入和写入适配器。工作站不会远程启动采集。正式联调前先核对[设备与驱动](drivers.md)、[控制链](graph.md)和[任务白名单](collector.md)。

## 在工作站验证

在源码根目录执行，选择新的输出目录。脚本只读仓库内的合成案例，无需 ROS 环境或网络。

~~~sh
uv run --locked python -m scripts.replay_collector --output runs/replay-demo
uv run --locked nav2-triage inspect runs/replay-demo/manifest.json
uv run --locked nav2-triage preflight runs/replay-demo/manifest.json
~~~

[回放脚本](../scripts/replay_collector.py)从 stale.mcap 读取 78 条合成消息，按任务选择 6 个话题，重写 76 条消息到 bag/replay.mcap。保留 CDR 字节、消息定义和原始时间。两条导航状态不在请求中。CLI 回读文件、比对摘要和通道计数并检查解码。离线的时限按源录制日志时间推进，读到结尾时提前结束。

- status.json 中 mode 为 offline_replay，completed 表示正常收尾且各选定话题至少写入一条消息。
- quality.json 保存各话题到达间隔和消息时间戳等统计。用 [collector-quality](quality.md) 核对文件并定位待复核区间。
- preflight.json 中 partial 反映现有调查还缺导航、日志和监测器历史信息。可分别查看工单需要的证据和本次采集实际覆盖的内容。
- 合成回放使用 Python MCAP 库，未经过 DDS 或 rosbag2。现场后端需要单独验证。

## 在 Linux 设备上录制

将 edge 目录整体复制到设备，在其父目录运行模块。要求现场授权、已加载 ROS 2 Humble 或 Jazzy 的系统 Python、rclpy、rosidl_runtime_py、对应消息包、提供 SequentialWriter.close 的 rosbag2_py 和已注册的 MCAP 写入插件。运行前用现场管理员配置的订阅权限核对 DDS 隔离。节点会参与 ROS 图发现，不创建运动指令发布者，不调用设备参数写入接口。

使用本机可信的策略、D1 任务和单独保留的工作站任务摘要。选择已有父目录下尚不存在的新目录。未设置 ROS_DOMAIN_ID 时按域 0 核对。

~~~sh
python3 -m edge.record task.json --policy site-policy.json --task-sha256 "$TASK_SHA256" -o capture-001
~~~

[主进程](../edge/record.py)在启动前复查任务及预算。工作进程重新发现话题和核对发布者，旧的准入结果不能代替本次检查。当前实现等待约 2 秒发现发布者，不满足准入时停止。希望保留启动期信息时要先使发布者可见，再在 recording 阶段开展复现。未保存采集开始之前的消息，不能保证收到启动首帧。

[ROS 2 适配器](../edge/ros2_recorder.py)只创建清单内的精确类型订阅，按原始序列化字节写入 rosbag2。Humble 和 Jazzy 使用不同的 TopicMetadata 构造参数。单线程处理回调，写入时间取采集主机的系统时间，超时按单调时钟计算。每约 2 秒复查一次图。图变化触发拒绝时停止接收，尝试封存此前区间。图轮询无法保证两次查询之间的发布者身份，也不能替代 DDS 权限控制。

## 判断结果

Ctrl+C 或向主进程发送 SIGTERM 请求停止。主进程监控启动、录制与收尾超时。查看输出目录的 [status.json 契约](../contracts/v1/collector-status.schema.json)。状态通过同目录临时文件替换写入，记录各话题已提交消息数、有效载荷字节数、首尾时间、停止原因和文件摘要。启动前的参数或授权错误仅在终端返回。

| 状态 | 退出码 | 解释 |
|---|---|---|
| preparing / recording / finalizing | 运行中 | 检查、接收和关闭写入器。异常断电时可能遗留中间状态 |
| completed | 0 | 达到时限或离线读完，各请求话题有消息，文件收尾检查通过 |
| partial | 1 | 人工结束、流量达到预算、缺少话题或图发生变化。检查 reason 和 artifact |
| blocked | 2 | 启动条件不符、白名单不匹配或目录已存在 |
| failed | 3 | 工作进程异常、写入或收尾失败。不要将残留文件作为完成记录 |

当前每次任务最多封存一个 MCAP 文件。Linux 子进程设置单文件大小上限，保留更严格的继承限制，低于 64 KiB 时拒绝启动。写前还会限制累计 CDR 字节。MCAP 含索引和文件开销，接近上限时收尾仍可能失败。状态、质量报告、日志和元数据不计入单个 MCAP 文件上限。可选的[故障窗口模式](retention.md)增加内存滚动、单次触发与磁盘余量检查。跨任务总配额留待后续。现场文件通过头尾标识、Footer 结构和大小检查后才登记摘要。完整性及数据质量仍需工作站回读复核。遇到断连或进程退出，参阅[中断处置与只读恢复](recovery.md)。

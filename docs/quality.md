# NT-013-D3 · 采集质量复核

录制完成后，先判断数据是否足以支持调查。车端[在线统计](../edge/quality.py)与离线回放共用一套实现。只统计写入器已接收的任务内消息，不新增话题订阅，不启动车端模型。话题、角色和类型取自[采集任务](collector.md)。

## 工作站操作

在源码根目录运行。回放请使用尚不存在的目录。

~~~sh
uv run --locked python -m scripts.replay_collector --output runs/replay-demo
uv run --locked nav2-triage collector-quality runs/replay-demo
~~~

示例中录制完成，/demo/scan 共 15 条，按日志时间计算为 10 Hz。第 6 至 15 条消息携带同一时间戳，重复 9 次，跨度 900 毫秒。命令输出 header_repeated:/demo/scan，退出码为 1。接下来应核对原始消息和传感器时钟。仅凭这个现象不能认定传输丢失、驱动故障或停车原因。

真实采集时，将[录制目录](recorder.md)从设备复制到工作站，保留 bag 子目录结构。指定工作站留存的原始任务，避免使用来源不明的任务副本。

~~~sh
uv run --locked nav2-triage collector-quality capture-001 --task task.json --json
~~~

[复核命令](../src/nav2_triage/application/collector_quality.py)默认读取目录内的 task.json。命令核对任务摘要、设备与任务编号、通道及计数、采集模式和时长、质量报告摘要，再读取 MCAP 核对大小和 SHA-256。摘要用于发现混用和损坏，不提供身份认证。命令不会解码整份 MCAP，也不代替工单的 preflight。

| 退出码 | 结果 | 操作 |
|---|---|---|
| 0 | observed | 本次可观测指标未命中提示条件，继续检查调查所需的证据覆盖 |
| 1 | review | 部分采集或有待复核项，查看 findings 和对应通道 |
| 2 | 输入错误 | 检查目录、任务、版本和文件摘要。旧录制没有报告时无法补推现场 QoS |
| 3 | 读取或处理失败 | 检查文件权限和运行环境 |

## 读懂指标

- **时间线**。现场用回调进入采集会话时的单调时钟计算到达间隔，用主机系统时间写入 MCAP。按写入顺序统计全局及各话题日志时间回退。离线示例按源文件日志时间排序并推进模拟时钟，无法还原当时的回调抖动、原始写入顺序、跨主机同步或网络延迟。
- **频率与抖动**。频率按首末样本之间的间隔数除以跨度计算。没有正跨度时留空。抖动是到达间隔的总体标准差，至少需要两个间隔。max_interval_end 是最长间隔末端的消息序号。所有序号按话题独立计数，从 1 开始。
- **异常间隔**。仅对 odometry、observation 使用周期假设。累计 5 个正间隔后，以此前最多 31 个正间隔的中位数为基线。超过 3 倍记为一次疑似空档，末条到结束超过同一阈值标记尾段静默。这是经验值，变频传感器需要人工复核。样本不足或事件型话题留空。空档数量不能换算成丢帧数。
- **消息时间戳**。仅对 HEADER_FIRST 清单内以 Header 开头的 ROS 2 类型读取普通大端或小端 CDR 的前 12 字节，包含封装头、秒和纳秒。不解码完整图像或点云。未知类型和无头消息留空。零值与前缀不可读分别计数，均打断连续比较。重复区间包含第一条原始消息。日志时间减消息时间的带符号极值用十进制纳秒字符串保存。跨时钟域时该差值无延迟意义。
- **QoS**。固定订阅请求，保存首次与最近一次通过准入的发布者可靠性、持久性取值集合。每次通过图复查后统计集合变化，保留曾出现的不兼容和未知策略。只比较这两项，不覆盖完整 DDS 协商或轮询间发生的变化。
- **丢消息事件**。按订阅记录中间件 message_lost 事件中累计值的最大值，避免重复相加。null 代表回放或事件不可用，0 代表已注册但未收到正数报告，无法排除本地排队、写盘或其他环节的损失。按 [Humble](https://github.com/ros2/rclpy/blob/humble/rclpy/rclpy/qos_event.py) 和 [Jazzy](https://github.com/ros2/rclpy/blob/jazzy/rclpy/rclpy/event_handler.py) 的回调接口分别接入。实际 RMW 支持仍待现场验证。

## 文件边界

正常收尾与部分采集先原子写入 [quality.json](../contracts/v1/collector-quality.schema.json)，再在 [status.json](../contracts/v1/collector-status.schema.json) 登记规范化 JSON 摘要。报告写入失败时保留已封存文件，状态为 partial，缺少质量摘要。强制终止、收尾失败或禁止启动时，不信任遗留的报告。工作站只接受带质量摘要的 completed 或 partial 状态。机器模式返回[复核结果](../contracts/v1/collector-review.schema.json)。

采集端每个话题只保留有限计数、极值、当前重复区间和有限长度的周期样本。现场验证还需对照双版本回调、实际中间件丢消息事件和写盘负载。

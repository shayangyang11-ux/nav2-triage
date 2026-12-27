# NT-013-D5 · 录制中断与证据恢复

[录制进程](recorder.md)优先尝试正常关闭写入器。如果进程来不及收尾，可用工作站命令从原始文件的开头保留连续、完整且验证通过的记录。原件只读。恢复副本始终标记为 partial，不能据此认定全部消息或故障前后窗口都已保留。

## 离线演练

在源码根目录使用新目录执行。演练只会异常退出自己创建的合成回放子进程。

~~~sh
uv run --locked python -m scripts.replay_interruption --output runs/crash-demo
~~~

[脚本](../scripts/replay_interruption.py)在第 36 条消息后将一个完整的 MCAP 块刷入文件，在第 51 条提交后跳过正常收尾退出。父进程检查退出码 71，恢复文件，并逐条核对话题、类型、CDR、时间戳和序号。预期恢复 36 条。其余 15 条仍在进程内存，不能从源文件推算其内容。此演练没有模拟硬件断电。

## 现场处置

1. 确认录制已停止，保存整个采集目录和独立留存的原始任务。Linux 版主进程和工作进程在运行时各持有共享目录锁。恢复要求独占锁。旧版本、网络盘以及复制到其他系统的资料无法依赖这项保护，只处理静止的本地副本。
2. 查看 status.json。completed 或 partial 使用 [collector-quality](quality.md) 复核，blocked 无需恢复。preparing、recording、finalizing 或 failed 且 bag 中存在单个 MCAP 文件时才尝试恢复。未触发的纯内存队列无法恢复。
3. 指定独立的新目标目录。工作站需要能容纳整个源文件及至少 1 MiB 余量。命令不会覆盖已有目录。

~~~sh
uv run --locked nav2-triage collector-recover capture-001 --task task.json --output recovered-001
~~~

退出码 1 表示已生成待复核副本，2 表示输入或校验不通过，3 表示处理或文件访问失败。使用 --json 获取[恢复回执](../contracts/v1/collector-recovery.schema.json)。bag/recovered.mcap 与 recovery.json 配套使用。回执最后写入，只有文件而无回执的目录不能作为成功结果。

- sealed_copy 表示原文件本身能通过结构检查，保留原始字节。rebuilt_termination 表示保留完整数据记录，舍弃截断尾部和不完整的汇总索引，补齐结束记录。支持顺序读取。不会在损坏区间之后搜索消息或补写缺失数据。
- checkpoint_counts 是最近状态快照中的提交计数，data.counts 是副本中回读到的实际计数。二者的差值无法直接解释为丢帧数。source_sha256 和 artifact.sha256 分别标识原文件与恢复副本。retained_prefix_bytes 表示原件中直接保留的前缀长度。
- 已提供的块校验或数据段校验失败时拒绝发布，完整文件还检查其可用的汇总校验。original_data_crc 为 false 或 unchecked_chunks 大于零时，部分原始校验缺失。结构可读不保证消息语义准确。受限于单文件、64 MiB 单条记录与解压块上限、ROS 2 CDR 和任务声明的话题类型。恢复不会生成现场 QoS、接收间隔或原始质量报告。

## 在线中断

发布者消失、图查询异常或执行器中断时尝试停止采集并保留已接收的数据。自动[窗口模式](retention.md)尚未触发时会锁定仍在队列里的前窗，标记 source_lost。手动模式仍要求先有人工标记。发布者消失的判定依赖图复查，设备停止输出但发布者仍在线时无法仅凭图判断。采集进程不会自动恢复订阅、移动机器人或修改参数。恢复连接后应重新核对准入条件，使用新目录开始独立采集。

主进程退出后，工作进程在下一次取消检查时尝试收尾。Linux 状态文件和质量报告替换后同步目录。写入器故障仍保留失败语义。真实主机锁、存储设备断电、DDS 重连及驱动行为待现场验证。

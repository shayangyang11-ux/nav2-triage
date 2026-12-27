# NT-013-D4 · 故障窗口与存储预算

适合在有限的现场复现时间内等待一次偶发异常。采集端只订阅[原任务](collector.md)允许的话题。触发前在内存中按时间、CDR 字节数和条数滚动淘汰。第一次触发后锁定历史，按接收顺序分批提交，继续接收触发后的消息，最终封存一个 MCAP。每个任务最多保留一个窗口，后续触发不会延长时间。需要启动阶段证据时使用[整段采集](recorder.md)。

## 在本机复现

在源码根目录运行，选择新输出目录。

~~~sh
uv run --locked python -m scripts.replay_collector --window --output runs/window-demo
uv run --locked nav2-triage collector-quality runs/window-demo
~~~

合成案例从源日志 0.98 秒开始。观测话题同一非零时间戳持续 400 毫秒后，采集会话在第 900 毫秒触发。保留区间为会话的 [400, 1300) 毫秒，等价于源日志的 [1.38, 2.28) 秒。区间左闭右开，按话题保留原有 CDR、日志时间、发布时间和序号。6 个话题中写入 46 条消息，另有 20 条在触发前已正常过期。整段模式共写入 76 条，剩余的 10 条在窗口结束后。示例复核退出码为 1，提示扫描时间戳重复。调查 preflight 仍为 partial，任务未包含全部上下文。

## 现场操作

按[录制运行时](recorder.md)准备可信现场策略、已核准任务与摘要。在 Linux 设备上指定本机[窗口配置](../examples/collector/window.json)。不传 --window 时沿用整段录制。配置不会扩展订阅、时间、文件大小或设备权限。配置随质量报告留档，不属于工作站签发的任务摘要。

~~~sh
python3 -m edge.record task.json --policy site-policy.json --task-sha256 "$TASK_SHA256" --window window.json -o capture-001
~~~

观察 status.json 的 window_progress。armed 表示正保留近期数据，triggered 表示已触发。约每秒更新，短任务可能直接结束。seen 是进入窗口的消息数，buffered_messages 和 buffered_bytes 是当前队列占用。counts 只计算已经提交给写入器的消息。

手动标记现场异常时，在另一终端进入同一父目录，确认已进入 recording 后执行一次。

~~~sh
touch capture-001/trigger
~~~

采集线程检查固定名称的普通文件，不读文件内容，不执行命令。采用首次观察到标记的时间，轮询间隔至少 50 毫秒，实际延迟还受调度和写盘影响。Ctrl+C 仍用于停止任务。只要手动触发时，将 repeat_role 和 repeat_ms 同时置为 null。

| 配置项 | 含义及约束 |
|---|---|
| pre_ms / post_ms | 正整数，各不超过一小时，总和不得超过原任务时长。任务截止时间优先 |
| repeat_role / repeat_ms | 可选。选定任务内支持读取 Header 的角色，非零时间戳连续相等且跨度达到阈值时触发。零值、无法读取、不同时间戳都会重置比较。阈值不能超过前窗 |
| buffer_bytes | CDR 有效载荷上限，最多 128 MiB 且不超过任务字节预算。Python 对象、DDS 队列和写入器另占内存 |
| max_messages | 最多 100000 条，限制小消息的对象开销。两个容量限制同时生效 |
| reserve_bytes | 磁盘剩余空间下限，至少 1 MiB。示例为 256 MiB，现场按设备需求设置 |
| silence_ms | 可选。与 repeat_role 共用观测角色。收到第一帧后未再收到消息达到该阈值时触发 arrival_gap。正整数且不能超过 pre_ms，留足轮询与调度余量。旧配置省略此字段 |

[EA-001 留证评测](edge-timing.md)对比重复和接收间隔两种触发。只配置重复时间戳时，停止发消息无法触发该条件。默认示例参数只用于合成案例，真实参数要根据消息速率和复现过程调整。窗口按单调时钟切分，主机系统时间回退不会改变保留顺序。离线示例使用源日志模拟该时钟。

## 存储与复核

- 启动前要求可用空间满足任务最大 MCAP 字节数、reserve_bytes 和额外 1 MiB 控制文件余量。运行中按约 250 毫秒或累计 1 MiB 写入复查，扣除当前 MCAP 可确认已分配的字节。任务字节上限内额外预估 64 KiB 加每条 64 字节文件开销。实际开销依赖写入器，仍需检查封存结果。
- 每次分批提交最多 32 条，收尾时排空剩余队列。写入器在首次提交时打开。未触发时只保留控制文件。不会删除其他任务目录。空间检查不能阻止其他进程抢占磁盘，不提供跨任务总配额。进程异常退出时内存数据可能丢失。
- 工作站使用 [collector-quality](quality.md) 和原任务复核。quality.json 的 window 保存本地配置、触发方式、相对时间、容量峰值、最低观测可用空间和消息去向。seen 等于 expired、evicted、unwritten 和实际写入总数之和。expired 是按时间正常淘汰，evicted 是因容量限制提前挤出，unwritten 包含未触发时释放的缓冲。三者都不能当作 DDS 丢消息数。质量报告的消息统计只覆盖提交的窗口，QoS 和中间件事件覆盖本次订阅全程。
- 未触发、预热不足、前窗内有容量挤出、后窗提前结束、单帧过大或磁盘余量不足时不会判为完成。启动时磁盘不足会 blocked，运行期间触及下限会停止提交并尝试封存为 partial。收尾失败的文件不能作为已完成证据。模拟丢失和回放测试无法代替真实设备的内存、写入延迟、丢消息及断电验证。

实现见[滚动缓存与磁盘检查](../edge/window.py)、[会话管理](../edge/recording.py)、[配置契约](../contracts/v1/collector-window.schema.json)和[边界测试](../tests/integration/test_retention.py)。

# NT-004 · 离线 Agent 调查

`nav2-triage investigate <manifest.json> --json` 对单次停车工单执行一次受限调查。安装和回查步骤见[项目首页](../README.md)。输入沿用[预检清单](preflight.md)。当前提供本地脚本模型 scripted_d01_v1，整条路径无需网络、ROS、付费模型或机器人控制权限。

## 从一份可回查的执行记录开始

~~~sh
uv run --locked nav2-triage investigate examples/incidents/stale.json
uv run --locked nav2-triage investigate examples/incidents/uncertain.json --json
uv run --locked nav2-triage investigate examples/incidents/stale.json --max-tools 2 --json
~~~

| 工单 | 预期动作与结果 |
|---|---|
| [观测过期](../examples/incidents/stale.json) | 5 次工具执行，第 6 步 submit。监测器报告无效源，扫描年龄 585 ms，配置阈值 500 ms。保留 TF 与其他观测源未排除的限制 |
| [正常保护](../examples/incidents/protection.json) | 5 次工具执行，第 6 步 submit。已配置区域触发且扫描新鲜，得到 expected_stop |
| [时钟分歧](../examples/incidents/uncertain.json) | 2 次工具执行，第 3 步 collect。返回 inconclusive，建议核实时钟来源。不会主动连接设备或启动采集 |
| [缺少运动反馈](../examples/stop/manifest.json) | 3 次工具执行，第 4 步 collect。要求补充连续里程计数据 |
| 过期工单加 --max-tools 2 | 退出 3，trace.reason 为 tool_limit，保留前两张回执，decision 为 null |

[示例调查报告](../examples/incidents/stale.investigation.json)使用固定运行 ID 和测试时钟，便于离线比较文件差异。样例中的零耗时没有性能含义。普通命令每次生成新的运行 ID 并按单调时钟计时。对比 [diagnose](diagnosis.md) 可独立核验领域判据。

## 读报告

- `trace.status` 为 completed、failed 或 cancelled。completed 表示通过了本地审核，仍可能得出 inconclusive。失败或取消时，accepted 和 decision 均为空。不得将失败解释为车辆故障。
- `trace.events` 逐条记录步骤、尝试、授权工具快照、上下文摘要、预算预留、调用意图及结果。事件序号在本次运行内递增。逻辑调用键由 run_id、步骤号和固定动作序号 0 组成。
- `trace.receipts` 保存每次只读查询的摘要、质量标记、耗时和代表性证据。使用同一份清单和 trace.run_id 执行 locate 可核对消息。工具保留关键样本引用，完整速度轨迹由诊断规则直接读取预检快照。
- `trace.accepted` 保存最终通过审核的动作。提交只能选择结论类别，补采只能选择需求代码。发布原因、边界、限制和后续建议由本地判据生成。报告不保存未通过的模型输出原文、异常原文或内部推理。
- [JSON Schema](../contracts/v1/investigation.schema.json)检查字段结构。[Investigation](../src/nav2_triage/application/investigate.py) 和 [Trace](../src/nav2_triage/harness/events.py) 加载时还核对运行作用域、事件顺序、上下文摘要、调用与回执、用量和结论类别。这些检查不提供数字签名。核验原始观测仍需可信录制与清单。

## 工具与信任边界

入口只解析一次清单并生成不可变预检快照。模型只能请求[动作契约](../contracts/v1/action.schema.json)定义的 inspect、collect 或 submit。inspect 只接受工具名、当前运行绑定的 recording_id 和原事件窗口。历史区间、部署信息和角色映射在预检时固定，模型不能修改窗口、提供路径、执行代码或注册新工具。

| 工具 | 前置工具 | 返回给模型的主要信息 |
|---|---|---|
| inspect_recording | 无 | 角色映射状态与事件消息数量 |
| inspect_clock | inspect_recording | 时间是否可比、受阻原因与样本引用 |
| trace_velocity_chain | inspect_clock | 各段运动状态、起始时间、持续时间、最大间隔和差异边界 |
| inspect_navigation | trace_velocity_chain | 导航目标状态及引用 |
| inspect_observation | trace_velocity_chain | 监测器动作类别、扫描年龄、超时配置与观测质量 |

1. [工具注册和授权](../src/nav2_triage/harness/policy.py)按依赖顺序创建固定清单，每步按已完成的检查和实时权限收窄。执行前、回执提交前以及发布前重新校验权限。越权或跨工单直接终止。
2. [上下文构造](../src/nav2_triage/harness/context.py)保留原始回执及最后一次缓存命中，移除更早的重复命中。超出上下文限额时停止。原始录制、话题名称、目标 UUID、工单编号、区域名和日志不会进入模型上下文。
3. [执行器](../src/nav2_triage/harness/executor.py)运行已审核的只读回调。先记调用意图，只有调查主循环能提交结果。超时和取消会终止等待并丢弃迟到结果。后台线程可能继续到回调自行结束，因此不支持任意插件或带副作用的操作。
4. [通用循环](../src/nav2_triage/harness/loop.py)要求最终动作逐项引用全部原始回执，包含空结果和反证。调用 ID 和有序证据列表必须匹配。[领域审核](../src/nav2_triage/application/verify.py)再核对运行、输入和录制摘要，独立运行 D01 判据。缺少关键工具、无依据的结论或错误补采原因均不能发布。

## 限额和失败处理

| 资源 | 默认上限 | 调整方式 |
|---|---|---|
| 逻辑步骤 | 8 | --max-steps，只能降低 |
| 真实工具执行 | 6 | --max-tools，可设为 0 |
| 调查墙钟 | 120,000 ms | --timeout-ms，独立的录制预检耗时另计 |
| 累计输入输出 | 60,000 单位 | --max-tokens，只能降低 |
| 每步上下文与输出预留 | 16,384 字节上下文，4,096 单位输出 | 由宿主控制 |
| 单次调用 | 模型 30 秒，工具与审核各 5 秒 | 同时受剩余总时间限制 |
| 单次工具输出 | 4,096 字节，最多 16 条证据引用 | 超限拒绝 |
| 付费预算 | 0 微美元 | 离线命令无付费路径 |

脚本模型用 UTF-8 字节数模拟输入输出额度，trace.accounting 为 offline_bytes。字段名中的 tokens 为统一接口单位，离线数值不能推算真实模型费用。请求发出前预留输入、输出和费用，收到回执后结算。用量不明时停止，metrics.usage_known 为 false。只有能够确认尚未发出的请求可在同一步重试一次。超时、已发送但结果未知的请求不会自动重试。

同一工具和同一作用域的首次重复请求复用原回执，再次重复触发 repeat_limit。缓存命中仍占逻辑步骤。格式不合规或引用、领域审核失败共用一次修正机会。模型只能看到固定错误代码。

命令正常完成退出 0，输入或参数错误退出 2，调查失败或处理错误退出 3，调查循环处理取消后退出 130。调查开始前的输入错误沿用[错误契约](../contracts/v1/error.schema.json)。默认事件记录保存在内存中。需要在崩溃后继续时，请在首次运行时加上 `--db`，见[恢复与回放](recovery.md)。

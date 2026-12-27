# NT-013-D1 · 只读采集任务与现场准入

D1 交付一份可复核的任务 JSON 和一个独立预检程序。工作站不远程派发任务，预检不会启动录制。需要采集时由现场操作员独立启动 [D2 录制运行时](recorder.md)。

## 工作站生成任务

在源码目录执行。样例对应一台使用差速底盘的合成设备。可在没有 ROS、Docker 和模型密钥的工作站运行。首次运行请使用尚不存在的输出文件。

~~~sh
uv run --locked nav2-triage collector-prepare examples/collector/request.json examples/collector/target.json --policy examples/collector/policy.json -o task.json --json
~~~

若要复核已有调查的补采需求，先用报告界面导出补采单或使用以下命令。PowerShell 7 示例显式保存 UTF-8，得到的任务引用该次调查的 run_id 和补采单摘要。

~~~powershell
uv run --locked nav2-triage capture-plan examples/investigation/stale.json --json | Set-Content -Encoding utf8 plan.json
uv run --locked nav2-triage collector-prepare examples/collector/request.json examples/collector/target.json --policy examples/collector/policy.json --plan plan.json -o follow-up.json --json
~~~

收到 prepared 后留存回执中的 task_sha256，设备端复查需要它。历史补采单没有独立的设备身份证明，交接人仍须核对工单、设备与现场版本。建议话题只能与已显式申请且获准的话题完全相同。未映射角色、外部观测源和话题不一致会拒绝生成，不自动翻译命名空间或漏掉需求。历史消息、指令文本和绝对时间窗不会进入任务。include_startup 仅传递起始时机要求。

| 输入 | 含义 |
|---|---|
| [请求](../examples/collector/request.json) | 工程师明确选择设备、任务标识、角色、时长、字节上限。必须包含现场全部运动角色 |
| [接入目标](../examples/collector/target.json) | 沿用 [NT-013-C](graph.md) 的控制链、话题、运动适配与发布节点 |
| [现场策略](../examples/collector/policy.json) | 设备管理员维护的独立白名单。逐项匹配角色、完整话题名和消息类型。还限定设备、域、发行版、快照年龄、最大时长和字节数 |
| [可选补采单](planning.md) | 用于发现遗漏。无法申请新权限，也不提供车端执行参数 |

样例策略允许 7 个话题，请求只选择其中 6 个。导航状态未申请，日志未授权，两者都不会进入任务。任务预算为 45 秒和 134217728 字节。任务中仅有 subscribe_only 和 mcap 两个固定操作设置，没有可执行脚本、路径、任意 ROS 参数或远程控制接口。设备端使用本地受信策略，勿从待检查任务旁自动选取策略。

## 设备端复查

进入授权的 ROS 2 终端。用 [ros2_probe.py](../edge/ros2_probe.py) 获取当前图快照。下面的 target.json 是已核对的现场接入目标，site-policy.json 是本机独立维护的策略，TASK_SHA256 取自工作站回执。单独运行 [collector_guard.py](../edge/collector_guard.py) 只依赖 Python 标准库。不要把仓库示例用作实车授权。

~~~sh
python3 ros2_probe.py target.json -o current-graph.json
python3 collector_guard.py task.json --policy site-policy.json --snapshot current-graph.json --task-sha256 "$TASK_SHA256"
~~~

| 结果 | 退出码 | 工程含义 |
|---|---|---|
| eligible | 0 | 任务、本站策略与快照在本次检查时一致。结果随快照过期，不能缓存为长期授权 |
| review | 1 | 发现无发布者、未知发布者、发布节点不符或意外多发布者，保留给现场复核 |
| blocked | 2 | 任务或策略变化、超限、域不符、缺少 MCAP 写入器、未查询话题、类型冲突或快照不在有效期内等 |

读取单个输入最多 64 KiB。重复键、通配符话题、未知任务字段、覆写已有输出均不允许。消息类型与策略精确匹配。图中存在其他话题不会扩大采集范围。探针与检查应在同一台已校时的主机上执行。字段 device_id 是人为分配的别名，摘要用于比对内容，不提供签名或身份认证。策略与预期摘要必须有可信来源。此阶段不审核运行时实际的消息流量、磁盘占用或系统权限。

完整契约见 [collector-request/v1](../contracts/v1/collector-request.schema.json)、[collector-policy/v1](../contracts/v1/collector-policy.schema.json) 和 [collector-task/v1](../contracts/v1/collector-task.schema.json)。

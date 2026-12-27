# NT-002 · 录制预检与证据回查

输入为本地[工单清单](inspection.md)。安装与 PowerShell 示例见[项目首页](../README.md)。本命令输出观测和限制条件，运行 [diagnose](diagnosis.md) 可进一步执行停车诊断。

## 连续使用两个命令

~~~sh
nav2-triage preflight examples/stop/manifest.json --json
nav2-triage locate examples/stop/manifest.json <evidence_id> --run-id <run_id> --json
~~~

将两处尖括号连同文字替换为同一份报告中的值。省略 `--json` 显示文本。也可以直接复核仓库里的[预检示例](../examples/stop/preflight.json)和[最后一条证据](../examples/stop/evidence.json)。静态示例固定运行 ID 以便检查差异。

~~~sh
nav2-triage locate examples/stop/manifest.json fbade28fdb95ec56793fea6a1f581b827a956aeafde3b38a9c27aada13dbb8a6 --run-id 11111111111111111111111111111111 --json
~~~

本例输出通道在 1.3 s 和 1.4 s 的平面速度均为零，上游最后一条窗口内消息在 1.2 s。中间平滑器、里程计等角色没有映射。因此报告状态为 partial，不能据此确定机器人实际停止或具体责任模块。

## 输入与映射

`window` 按 MCAP 记录时间选择 [start_ns, end_ns)。可选的 `history_ns` 是 uint64 十进制字符串，默认 "0"。历史区间为 [max(0, start_ns − history_ns), start_ns)，证据的 phase 分别为 history 和 event。请求的历史超出时间零点、早于全包首条消息、角色无历史样本时分别提示。存在历史样本也不能保证覆盖后续诊断所需的超时周期。

每个 `topics` 值都要填部署后的完整话题名。以下示例片段展示另一台机器人的配置，仅在核实实际时钟来源后使用相应声明。

~~~json
{
  "history_ns": "500000000",
  "topics": {
    "upstream": "/fleet/robot42/cmd_vel_nav",
    "output": "/fleet/robot42/cmd_vel"
  },
  "role_clocks": {
    "upstream": {"domain": "simulation", "source": "sim01"},
    "output": {"domain": "simulation", "source": "sim01", "publish_on_log_clock": true}
  }
}
~~~

| 映射状态 | 含义 |
|---|---|
| resolved | 唯一匹配。event_count 为 0 时窗口中没有对应消息 |
| unmapped / absent | 清单无此角色 / 录制中无此话题 |
| shared_topic / ambiguous | 多个角色共用一个话题 / 同一话题有多个通道 |
| wrong_type | 指令类型不在[运动配置](motion.md)接受范围内，或里程计类型不是 Odometry |

仅 resolved 角色产生证据。观察、导航和监测器按实际消息类型提取 LaserScan 扫描摘要、GoalStatusArray 目标列表和 CollisionMonitorState 动作。每条目标状态消息最多保留 64 个目标，超过上限标记解码错误。其他类型只保留可用的时间和定位信息。

## 时间判断

- 默认假设同一个 MCAP 的记录时间来自同一记录器，沿用清单的 clock_domain 和来源标识 recorder。合并多机文件时须在 role_clocks 显式标出不同来源。不确定时使用 unknown。系统不会自动推断设备同步或估算跨机校时误差。
- 有效事件角色少于两个、未知或混合时间域、来源不一致、相关通道整包记录时间倒退、所选区间同一来源物理顺序倒退等均会使 clock.comparable 为 false。保留文件顺序并报告原因。乱序写入也可能导致拒绝比较，不能直接推断设备时钟被重置。
- 发布或消息头时间在所选区间同一通道内出现正时间戳回退时也会阻止比较。默认只保留原值。仅在明确声明 publish_on_log_clock 或 header_on_log_clock 且通过预检时计算相应记录时间差。声明后缺失、无效或非正的对应时间会阻止比较。无头 Twist 的 header_ns 为 null。发布时间可能由录制器用记录时间填充，差值不能直接当作传输延迟。
- cadence 列出事件窗口内重复时间戳数量、相邻样本最大间隔和最后一条记录到窗口右端的距离。不可比较时不输出时差。等时刻没有先后依据，最大间隔也不能直接证明设备丢帧。
- 速度取线速度 x、y（m/s）和角速度 z（rad/s）。不补零，不插值。解码失败或非有限值保留消息引用和质量标记。

## 引用与运行限制

[预检契约](../contracts/v1/preflight.schema.json)包含每次新生成的 run_id 和各条[证据](../contracts/v1/evidence.schema.json)。input_sha256 绑定规范化清单和整包摘要，parameters 仅检查路径，不读取或绑定参数文件内容。观测 ID 额外绑定算法版本、运行、角色、通道、序号和消息载荷摘要。ordinal 从该通道整包第一条消息的 0 开始，独立于时间窗和发布者 sequence。

locate 在本地重新扫描并复核引用，无需数据库。它验证输入和引用是否一致，不提供身份认证或历史运行存在性证明。每次调用都需要读完整包。仅缓存映射话题在历史和事件区间的规范化样本，最多 10,000 条，含映射冲突候选。超限返回 window_limit，请缩短窗口。按[离线输入限制](inspection.md)使用可信文件。

检查完成时退出 0。ok 表示预检无警告且记录时间可比，partial 表示存在限制，no_data 表示没有已解析角色的事件样本。格式错误、超限或引用不匹配退出 2，I/O 或处理故障退出 3。错误结构沿用[错误契约](../contracts/v1/error.schema.json)。

# NT-013-D6 · 采集证据包

在工作站将一份已封存的采集或一份[中断恢复副本](recovery.md)交给另一名工程师。导出和复核均在本地进行，不启动 ROS、模型或工单服务。导出成功后可独立传递一个 ZIP。保留控制台显示的整包 SHA-256，接收方可用独立取得的摘要核对。

## 用合成案例复现

在源码根目录执行，录制目录和输出 ZIP 都应选择新名称。

~~~sh
uv run --locked python -m scripts.replay_collector --window --output runs/window-demo
uv run --locked nav2-triage collector-export runs/window-demo --target examples/collector/target.json -o runs/window.zip
uv run --locked nav2-triage collector-verify runs/window.zip --json
~~~

应看到 46 条消息、offline_replay、completed 和 header_repeated:/demo/scan。completed 描述录制流程。findings 仍提示工程师回查重复的时间戳。已收到发布方摘要时可执行以下命令，将占位符替换为 64 位小写十六进制摘要。

~~~sh
uv run --locked nav2-triage collector-verify runs/window.zip --sha256 <archive-sha256>
~~~

## 现场和中断恢复

现场采集目录通常只含状态、质量报告和录制。通过 --task 指定工作站保留的原始任务，省略时只查找采集目录内的 task.json。通过 --target 显式选择编制任务时的设备配置，校验设备别名、配置摘要、控制链、话题及类型。省略时不附带设备配置，任务中仍保留 target_sha256。

~~~sh
uv run --locked nav2-triage collector-export capture-001 --task task.json --target target.json -o capture-001.zip
uv run --locked nav2-triage collector-export recovered-001 --task task.json -o recovered-001.zip
~~~

- 正常和部分录制使用 status.json 指向的唯一 MCAP。状态引用了 quality.json 时必须提供匹配报告。未绑定质量报告的旧录制会标明 quality_unavailable。没有录制文件的空窗口不能导出。
- 对 failed 或未收尾的目录先执行 [collector-recover](recovery.md)，再导出恢复目录。恢复包只带任务、恢复回执、恢复后的 MCAP 及可选设备配置。保留原始文件摘要、最近检查点计数和回读计数。origin 固定为 recovery，state 固定为 partial，不生成虚构的现场质量数据。
- 两个命令均支持 --json。退出码 0 表示打包或验包成功，2 表示输入或证据校验失败，3 表示文件访问或处理失败。判断证据可用性请另看 index.state、index.origin 和 index.findings。需要调查时再[导入工单](capture-import.md)。

## 文件边界

| 成员 | 内容 |
|---|---|
| bundle.json | [版本化索引](../contracts/v1/collector-bundle.schema.json)，包含设备、任务、模式、来源、状态、话题计数、复核提示和每个证据文件的字节数及 SHA-256 |
| task.json | 经过核对的任务，保留策略摘要、目标摘要及可选补采来源 |
| target.json | 显式选定且匹配任务的设备配置，可选 |
| status.json、quality.json 或 recovery.json | 原始采集状态及绑定的质量报告，或恢复回执 |
| bag/*.mcap | 原始录制或恢复文件，二者只取一个 |

[导出器](../src/nav2_triage/adapters/storage/bundles.py)按固定顺序生成无压缩 ZIP，使用固定的条目时间和权限。输入字节相同时可重复产生相同摘要。暂存于目标同卷，建议预留录制大小加至少 1 MiB 空间。回读验证成功后才发布，拒绝覆盖已有路径。非 Windows 目标文件系统需支持硬链接。

[验包逻辑](../src/nav2_triage/application/bundles.py)直接读取 ZIP，不解压到目录。限制成员名、数量、类型和 JSON 大小，逐项重建索引，并流式复核 MCAP 结构、可用 CRC、摘要、通道、消息类型和每个话题的计数。原始采集还核对有效载荷总量和首末日志时间。手工修改或重新压缩可能破坏约定格式。机器输出见[验包回执](../contracts/v1/collector-bundle-check.schema.json)。

不会递归收集现场策略、环境文件、日志、工作台数据库或其他录制。包内 MCAP 按原样保存，可能含敏感传感器数据。设备配置可能含节点和端口信息。导出不加密、不脱敏。摘要可检测与已知副本的差异，无法单独证明采集者身份。

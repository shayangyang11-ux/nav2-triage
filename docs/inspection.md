# 离线检查 · inspect v1

`nav2-triage inspect <manifest.json> --json` 读取单份工单并将一份 JSON 写到标准输出。省略 `--json` 可查看文本表格。安装步骤见[项目首页](../README.md)。

## 准备工单

从[示例清单](../examples/stop/manifest.json)复制并修改。清单使用 UTF-8，可含 BOM，最多 64 KiB。拒绝重复键、未知字段、无效类型和非有限常量。字段定义以[输入 Schema](../contracts/v1/manifest.schema.json)为准，跨字段和路径检查在运行时执行。

| 字段 | 约定 |
|---|---|
| schema_version | 字符串 `"1"` |
| incident_id | 1 至 96 个字符，首字符为英文字母或数字，其余可包含点、下划线和连字符 |
| recording | 相对清单所在目录的单个 MCAP 文件 |
| window | start_ns 和 end_ns 是十进制纳秒字符串，满足 0 ≤ start_ns < end_ns ≤ 2⁶⁴。左闭右开，按 MCAP log_time 统计 |
| clock_domain | system、simulation 或 unknown，inspect 按声明回显。时钟检查由 [preflight](preflight.md) 执行 |
| history_ns、role_clocks | 可选。预检使用的历史长度与各角色时间源声明，不改变 inspect 的事件窗口统计 |
| deployment | 可选。[诊断规则](diagnosis.md)使用的现场配置声明，包括配置编号、目标 ID、停车区域名称和超时值 |
| topics | 可省略。把 upstream、smoothed、output、odometry、observation、navigation、monitor 映射到以 / 开头的完整话题名 |
| parameters | 可省略或为 null。若提供，相对路径必须指向存在的文件。本阶段只校验引用，不读参数内容 |

引用路径不接受绝对路径、网络共享路径、父目录跳转、符号链接和 Windows 目录联接。请将工单放在可信本地目录中，检查期间保持文件和目录不变。

## 读结果

[成功报告](../contracts/v1/inspection.schema.json)包含整包 SHA-256、字节数、时间窗、通道与警告。对照[预期结果](../examples/stop/inspection.json)可核验以下信息。

- `file_stats` 与 `window_stats` 分别统计整包和窗口。时间范围取实际消息最早和最晚记录时间。没有消息时数量为 0，两个时间为 null。通道内的 file 和 window 遵循同一规则。
- 按 channel_id 分开列出同名话题。出现同名话题时给出 duplicate_topics。未配置映射或整包没有对应话题才列入 missing_roles。已登记但窗口无消息的通道仍然保留。
- `decode_status` 只抽检各通道按文件顺序遇到的第一条消息。sample_ok 代表该样本可解码，unsupported 代表不支持的编码或类型，decode_error 表示样本解码出错，no_sample 表示未录到样本。统计计入不可解码的消息。
- `read_mode` 固定为 full_scan。has_chunk_index 只说明是否见到块索引。对提供了校验值的数据段、块和摘要检查 CRC。当前单条记录和声明的未压缩块大小上限为 64 MiB。该限制不保证进程总内存上限，也不提供针对恶意文件的隔离。

| 退出码 | 语义 |
|---|---|
| 0 | 已生成检查结果，可能存在数据缺口或解码警告 |
| 2 | 参数、清单、路径或录制无效。按[错误 Schema](../contracts/v1/error.schema.json)中的 code 区分原因 |
| 3 | 读取或内部处理失败，检查文件权限和运行环境 |

## 复现合成录制

[生成脚本](../scripts/make_sample.py)直接写入两个 geometry_msgs/msg/Twist 通道的 CDR 数据。录制完全由脚本生成，供本项目示例和测试分发，无客户日志、现场数据或第三方录制。1.0 至 1.6 秒每 100 毫秒一个采样点。1.3 和 1.4 秒时上游缺少采样，输出通道各有一条显式零速。其余采样点线速度均为 0.4 m/s。两者的差异由[集成测试](../tests/integration/test_inspect.py)直接解码核对。`inspect` 当前只报告覆盖和解码状态，不进行速度链分析。

以下命令会覆盖仓库内的合成文件、导出的 Schema 和预期报告。修改后应审阅差异。

~~~sh
uv run --locked python scripts/make_sample.py
uv run --locked python scripts/export_contracts.py
uv run --locked pytest -q
~~~

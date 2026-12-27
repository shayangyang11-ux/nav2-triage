# NT-007 · 云端调查与独立对照

本地运行仍是默认值。仅 `cloud` 命令在收到匹配的确认摘要后才会请求付费服务。浏览报告、预览、回放、比较、运行测试均无需密钥。合成案例和模拟响应只用于验证接入流程，不能据此判断模型优劣。

## 1　先看发送范围

从[项目根目录](../README.md)运行以下命令。两个预览都在本机完成，分别返回[外发清单](../contracts/v1/cloud-preview.schema.json)和确认摘要。

~~~powershell
$cli = ".\.venv\Scripts\nav2-triage.exe"
$case = "examples/incidents/stale.json"
& $cli cloud $case --provider deepseek
& $cli cloud $case --provider qwen
~~~

| 选择 | 模型及服务 | 本地环境变量 |
| --- | --- | --- |
| deepseek | [DeepSeek Flash](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)，api.deepseek.com | DEEPSEEK_API_KEY |
| qwen | [Qwen3.7 Plus](https://help.aliyun.com/zh/model-studio/qwen3-7-plus)，[百炼北京兼容接口](https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope) | DASHSCOPE_API_KEY |

按需在本机凭据管理工具或当前进程的环境中配置密钥。Windows 用户环境变量保存后，新打开的终端会继承。CLI 不读取 .env，不接受明文密钥参数。请勿把密钥放入清单、仓库、聊天或截图。

确认前检查目的地、模型、提示版本、字段清单和预算。仅传递固定指令、本步可选动作、步骤和纠错代码，以及回执临时编号、工具名、状态、白名单内的枚举、数量、间隔、持续时间、传感器观测年龄和超时阈值。v5 协议在启用调查规划时另发送候选状态代码、临时回执编号、剩余步数与工具次数、排序后的检查名称。补采单只留在本地。禁止发送 MCAP、路径、话题名、原始日志、绝对时间、目标标识、运行 ID、证据哈希和原始传感器消息。明细见[请求投影](../src/nav2_triage/adapters/models/disclosure.py)。这些摘要仍可能包含业务信息，真实工单须先确认组织允许外发。

确认摘要绑定输入指纹、模型配置、提示摘要、字段策略和限额。它用于防止误用旧配置，不是身份凭据或一次性票据。相同输入重复执行会重新计费。

## 2　确认后单独运行

仅在接受外发与计费时运行。分别复制对应预览中的 64 位摘要替换下方占位符。输出文件须为尚不存在的 HTML。每行启动一次独立调查，无需另行运行以获取 JSON。

~~~powershell
& $cli cloud $case --provider deepseek --approve "<DeepSeek 摘要>" -o deepseek.html
& $cli cloud $case --provider qwen --approve "<Qwen 摘要>" -o qwen.html
~~~

单次最多 8 步、6 次工具执行、60,000 个累计 token、每步输出 512 个 token。模型等待上限 30 秒，调查上限 120 秒，预检另计。默认预算 200,000 微元即 0.20 元。可用 `--budget-microcny` 下调，预览及正式运行都要指定相同数值。

两家均通过 Chat Completions 调用同一个 decide 函数，关闭思考和流式输出，温度参数设为 0。模型选择检查、提交类别或申请补采。临时编号在本地还原为原始回执，Harness 和领域校验器独立核验所有引用与结论。工具调用约定见 [DeepSeek](https://api-docs.deepseek.com/zh-cn/api/create-chat-completion/) 和 [百炼](https://help.aliyun.com/zh/model-studio/qwen-function-calling)。

### 费用解释

2026-12-24 计价快照采用 [DeepSeek 高峰期未命中价](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) 和 [Qwen 北京短上下文档](https://help.aliyun.com/zh/model-studio/qwen3-7-plus)。每百万输入 2 元、输出 8 元。每次按请求体字节数加 1,024 的模板余量预留输入，再预留全部输出额度。响应使用厂商返回的输入和输出 token 数量结算估价。每次估算微元数为输入数 × 2 加输出数 × 8。未计入优惠、缓存命中、低峰、免费额度或后续调价，以服务商账单为准。客户端预算不能代替服务端扣费限制。

- 报告中的 **Agent 轨迹** 展示模型、用量、估价和外发清单。响应事件的 returned_model 保留厂商返回的模型名，可能仍是动态别名。
- 用量缺失、请求超时或传输结果不明时停止，usage_known 为 false。已知费用只覆盖有回执的请求，不能把缺失部分当作免费。当前适配器不自动重试、重定向、切换供应商或恢复付费会话。
- 本地校验不通过允许一次纠错。耗尽预算或服务失败时，调查终态仍为 failed。rule_fallback 单列本地规则判断，不计入云端成功。如果缺少凭据或在发起前被拒绝，可直接使用 diagnose。
- 成功退出码为 0，输入或授权错误为 2，执行失败为 3，取消为 130。若 HTML 写入失败，请先查看标准输出与账单，避免重复请求。

## 3　离线比较

从两份 HTML 中分别点击“导出 JSON”，将文件保存为 deepseek.json 和 qwen.json。也可在上述正式调用中同时使用 `--json` 获取[同一报告契约](../contracts/v1/report.schema.json)。本地报告比外发摘要详细，包含证据和部署配置，分享前应核对授权。

~~~powershell
& $cli compare-cloud deepseek.json qwen.json --json
~~~

[对照输出](../contracts/v1/cloud-comparison.schema.json)列出供应商、请求与返回的模型标识、终态、耗时、尝试、工具执行、拒绝次数、token 和已知估价。仅支持同一输入、相同工具和策略配置、不同厂商及不同运行 ID。至少一方失败时 same_decision 为空。两个结果一致只表示通过了相同的本地判断，不能替代独立标注或未见案例评测。

[协议测试](../tests/integration/test_cloud.py)使用模拟传输，独立验证响应格式、费用、错误传播、外发边界和比较行为。

## 4　真实联调记录 · 2026-12-24

版本 0.1.0.dev7，使用[公开合成工单](../examples/incidents/stale.json)，每家独立执行一次。两次均使用 d01_cloud_v1、D01 工具 v1、相同预算和非思考模式，模型服务返回的名称与请求别名一致。计时从预检后开始。下表取自[对照结果 JSON](../examples/incidents/stale.cloud-comparison.json)，费用为按返回用量计算的估价。

| 模型 | 终态 | 请求 / 执行工具 | 输入 / 输出 token | 耗时 | 估价（元） |
| --- | --- | --- | --- | --- | --- |
| deepseek-flash | completed · submit | 6 / 5 | 4,575 / 321 | 4.088 s | 0.011718 |
| qwen3.7-plus | failed · correction_limit | 5 / 3 | 3,565 / 162 | 9.698 s | 0.008426 |

DeepSeek 完成录制、时钟、速度链、导航目标和观测检查。经本地复核，平滑指令仍在运动区间，输出指令进入零速区间。监测器报告无效源，扫描年龄为 585 ms，配置超时为 500 ms。仍需排查 TF 与其他观测源。

Qwen 完成前三项检查后，第 4 步和第 5 步的终止动作均缺少必需的回执引用。日志记录两次 missing_citation，随后触发 correction_limit。系统没有保留被拒绝的原文，不能确定具体漏了哪些编号。报告中的 rule_fallback 来自本地规则，云端结论为空，same_decision 因此为 null。

两份报告均已离线核对输入快照、HTML 和 JSON 一致性，并从 MCAP 重算全部八张工具回执。两个厂商的响应均包含用量。由于一次运行提前终止，不能按该次费用比较完成任务的成本。此记录仅用于接入验收，模型能力结论留待 NT-008。

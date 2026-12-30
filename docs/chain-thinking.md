# P3-G · 开启思考能否改善速度链路判断

在 [P3-F](chain-inquiry.md) 的隔离工单上分别测量结论正确率、必要证据覆盖、过度归因、未交付、请求耗时和估算费用。目标是分离“看见同样的证据后能否判断正确”和“能否自主找到这些证据”。本实验只回答前一个问题。

## 设计

- 固定 `deepseek-flash` 和 JSON 输出。开启组发送 `thinking.type=enabled` 与 `reasoning_effort=high`，关闭组显式发送 `thinking.type=disabled`。两边都省略温度。调用参数依据 [DeepSeek 思考模式说明](https://api-docs.deepseek.com/zh-cn/guides/thinking_mode/) 和 [JSON 输出要求](https://api-docs.deepseek.com/zh-cn/guides/json_mode/)。
- `single` 只发一次开启请求，使用驱动配置混入其他批次的工单。它只能验证调用和该例结果。`paired` 选 7 种部署各自的第一轮，附加材料缺失和跨批次拼接两例。每例两种模式各请求一次，交替先后顺序，合计 18 次。7 种部署源于同一隔离实验，交接情境复用了其中两例。
- 每次给出全部 5 类材料，缺失项用空对象表示。只发送隔离实验的消息计数、规范化话题和类型、匹配情况、启用与生命周期状态、任务和可选结论。案例标识、答案、评分、路径、代码及原始录制留在本地。该入口不能接收用户工单。
- 模型只输出结论和引用名称。宿主按引用用原 Harness 重读所选证据，独立核对 P3-F 的预设条件。同步给出只依赖这些材料的规则复核结果，不用复核结果替换原答案。全读规则作为基线。引用数不代表模型主动调用工具的次数。
- 外部响应仅保存通过校验的枚举、计量、耗时和推理标记。推理标记来自非空的相应响应字段或正数推理用量，不能凭请求参数推断。截断、空答或重复引用计未交付。响应无法计量、型号不符或传输失败立即停止，不自动重发。使用已存在的输出目录也会停止。

## 复核请求

从项目根目录预览，不读密钥。批次摘要绑定模型、请求、顺序和本地归档。摘要是内容校验值，不授予调用许可。

```powershell
python -m scripts.chain_thinking --preview --scope single
python -m scripts.chain_thinking --preview --scope paired
```

仅在确认授权和使用额度后，通过 `--scope` 选择同一范围，以 `--live 审批摘要 --output 新回执目录` 发起批次。每请求按输入 2,048、最大输出 2,048 tokens 预留。以 [DeepSeek 价格表](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) 的高峰未命中单价估算，输入和输出每百万 tokens 分别按 2 元和 8 元计算。单例预留 ¥0.02048，配对预留 ¥0.36864。价格可能变化，实际以服务商账单为准。

完成批次后可在无密钥的环境复核。以下命令假定已有完整配对回执，单例需改用 `--scope single` 和对应目录。

```powershell
python -m scripts.chain_thinking --scope paired --record runs/p3g/live --output runs/p3g/report
python -m scripts.chain_thinking --scope paired --record runs/p3g/live --output runs/p3g/report --verify
```

输出为 `report.md` 和 `report.json`。复核验证请求摘要、回执结构和报告字节，不能证明服务商身份或历史底层模型版本。单轮比较不用于推断普遍胜率。

# NT-011-D · 调查决策与现场补采

## 从一次停车调查开始

打开试用包 demo/index.html 的“调查决策与现场补采”。对照同一激光扫描的日志与变换证据，按步骤查看当时可用的回执、剩余次数和实际选择。也可在源码根目录离线运行。

~~~sh
uv run --locked nav2-triage report examples/transforms/covered.json -o covered.html
uv run --locked nav2-triage capture-plan examples/configuration/multiple.json --json
uv run --locked python -m evals --output runs/planning-demo --followups
~~~

在 covered 中，前 3 步检查通道、时钟和速度链。第 4 步根据已定位的输出边界和监测通道覆盖，先查监测器。第 5 步可见扫描仍新鲜，需确认导航任务仍在执行。第 6 步可用一次工具执行。三个候选检查中，重建变换链能核对查询是否落在采样范围内，还能保留邻近日志。第 7 步查看反证和补采单。录制侧可计算，仍需核查节点接收顺序与缓存。

| 样例 | 需要进一步区分的情况 | 主要补采内容 |
|---|---|---|
| investigation/first-frame | 传感器晚启动或漏录 | 从启动阶段记录扫描发布、首帧接收与丢包统计 |
| investigation/stale | 时间戳停滞或传输延迟 | 同步记录扫描头、发布和接收时间 |
| investigation/tf | 共享日志源或真实查询失败 | 调用者、查询时刻、动态变换和启动外参 |
| transforms/future | 发布延迟或录制缺口 | 查询前后动态变换的时间戳和接收记录 |
| transforms/unknown | 查询参数不全 | 查实际目标时刻和补偿配置 |
| configuration/multiple | 前后两个观测源均参与超时检查 | 核对 /demo/scan 和 /demo/rear_points 的分别接收情况 |
| configuration/protection | 保护停车与配置一致 | 不生成补采单 |

## 交付契约

- 设置 deployment.investigation 或绑定部署参数后，使用 d01_evidence_v1。基础工单和旧版归档保留原流程。仅绑定参数的工单不因此获得额外追查工具。
- 运行记录 trace.events 的 request 项包含 guidance。每步仅使用已提交的原始回执和宿主授权的工具，按接收次序从 1 编号。缓存命中不会增加支持票数。候选项可回查原始回执中的证据 ID。steps_left 包含本步，tools_left 计算实际执行与中断重派，工具成本按一次新执行及其超时上限表达。费用和用量继续由 Harness 独立预留与结算。
- 当前采用确定性优先级，未计算故障概率或训练信息增益模型。扫描仍新鲜时优先重建已映射的变换链，其次查匹配日志。没有 TF 映射时优先考虑日志和扫描历史。扫描过期或无首帧时优先查历史。候选集合限定为扫描超时、传输或时间戳异常、变换问题。建议次序与实际选择分别保存，允许在授权内选择其他检查。
- 单次调查至多 8 步、6 次工具执行、一次可选路径追查。必须预留最终提交步骤。必查项无法执行时保留失败，不用未校验的判断签发补采单。超时、取消、失败不发布判断。云端 v5 只增加候选代码、临时回执编号、排序后的工具名和剩余次数。现场话题、坐标和补采正文不外发。
- [补采单契约](../contracts/v1/capture-plan.schema.json)包含运行标识、输入与录制摘要、目的、窗口、通道来源和已引用证据。manifest 表示清单声明，parameters 表示参数快照，suggested 需要现场确认，unmapped 需要补全。话题名称不能证明数据已录到。时间是参考录制的纳秒左闭右开区间。无效源调查从事件前至少一个超时周期、扫描年龄和三个允许采样间隔中的最大值再加对齐余量开始，保留原事件窗。启动外参或首帧需要额外保留启动记录。跨时钟不推算统一的监测事件时刻。
- 报告可导出独立 JSON。capture-plan 默认创建新运行，使用 --db 与 --run-id 可复核同一归档。退出码 0 表示已有补采单，1 表示没有可签发的补采单，JSON 模式输出 null。补采单仅用于人工交接，分享前检查话题名等部署信息。复现时按新事件对齐窗口，勿直接套用旧的绝对时间。

## 模块边界

| 组件 | 责任 |
|---|---|
| application/hypotheses.py | 从同一组回执派生阶段状态与最终假设，保留原始证据 |
| application/planning.py | 为当前证据选择检查顺序，按每步回执前缀重算历史建议 |
| harness/protocol.py、context.py、events.py | 通用不可变契约、上下文容量与指纹、预算和重试校验，无 Nav2 依赖 |
| application/findings.py、report.py | 从快照重新执行已选工具，核对发布条件、假设和补采单。内部一致性不等同于文件来源认证 |
| application/collection.py | 按已验证的判断、实际工具结果与配置生成补采项 |
| interfaces/report/planning.js | 展示决策前状态与本步选择，导出补采单 |
| evals/planning.py | 复用已有报告核对 10 个分支，样本总数保持 12 |

当前验证使用合成录制、离线脚本和双厂商协议模拟。尚未测量现场有效补采率或人工排查节省时间。[NT-011-E](runtime.md) 已支持调查策略、独立工具耗时与调度对照。跨运行补采关联由 NT-012 处理。

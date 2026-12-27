# NT-006 · 离线诊断报告

用浏览器打开[扫描观测过期报告](../examples/incidents/stale.report.html)。从 GitHub 查看时，先将原始 HTML 保存到本地。页面在启用 JavaScript 的现代浏览器中运行，脚本、样式与数据都在这一个文件中。浏览无需 Python、数据库、MCAP、Node.js 或网络。

![扫描观测过期案例的时间轴和选中记录](report-overview.png)

## 复核一次停车

1. 从时间轴的 **+400 ms** 开始。上游和平滑指令仍为 0.4 m/s，输出进入零速区间。点右侧“里程计报告静止”，可查看 **+500 ms** 的里程计反馈。两者相隔 100 ms，时刻均相对事件窗口起点。
2. 点“判断依据”。扫描消息在 **+380 ms** 写入，消息头却早于事件窗口。计算使用监测器记录时间 1,995,000,000 ns 减去扫描消息头 1,410,000,000 ns，得到 **585 ms**。样例超时阈值为 500 ms，对齐容差为 50 ms。点“监测与扫描”的记录数，核对 7 条相关记录，包括窗口前的采样。
3. 点“定位”回到图上，再点“记录详情”。页面显示规范化证据、原始时间戳、通道内从零开始的序号、载荷摘要和回查命令。复制命令后将占位符替换为原清单路径，使用 [locate](preflight.md) 从 MCAP 重读。HTML 不包含原始二进制数据。
4. 从“回执引用”跳到 Agent 轨迹，核对工具收到了哪些事实，再点回执中的通道序号返回记录。工具的直接引用只是判据所用证据的子集。执行日志中的毫秒数相对调查启动，与录制时间轴独立。仓库示例的运行 ID 和计时器固定，零毫秒无性能含义。

监测器报告无效源，扫描过期有记录支持。仍需核查 TF 与其他观测源。当前样例为离线合成录制，未验证机器人现场行为。

## 操作与读图约定

- 时间轴按记录时间绘制。切换 Vx、Vy、ωz 查看速度分量。各速度通道共用所选分量的纵轴范围。点表示真实采样，阶梯线用于读图，超过最大间隔或缺少速度值时断开。扫描竖线和状态菱形表示收到消息。空白处不推定零速或停机。
- 单击轨道选中横向最近的采样。时间轴获得焦点后，左右键逐条切换，上下键跳至相邻有数据的通道。放大以选中采样为中心。查看前置历史时，负值表示事件起点之前。时间戳以字符串交付，在浏览器使用 BigInt 求差后换算像素。
- 证据库按文件物理顺序分页，可按通道、时段、判据分组、回执引用和文本组合筛选。点击“清除筛选”恢复全部。重合的采样可在证据库逐条定位。
- 时钟不可比时停用公共时间轴，改为核查分通道时钟与阻断原因。缺少采样时保留缺失提示。失败或取消的调查只展示已有证据和执行轨迹，不补发规则判断。

## 创建和保存

在[项目环境](../README.md)中指定一个尚不存在的 HTML 文件。以下命令分别生成三种案例。

~~~sh
uv run --locked nav2-triage report examples/incidents/stale.json -o stale.html
uv run --locked nav2-triage report examples/incidents/protection.json -o protection.html
uv run --locked nav2-triage report examples/incidents/uncertain.json -o uncertain.html
~~~

复核[已有调查](recovery.md)时，同时传入数据库和运行 ID。以下 PowerShell 命令保留原始运行 ID 和事件记录。

~~~powershell
$cli = ".\.venv\Scripts\nav2-triage.exe"
$case = "examples/incidents/stale.json"
$db = ".\triage.sqlite"
$run = & $cli investigate $case --db $db --json | ConvertFrom-Json
& $cli report $case --db $db --run-id $run.trace.run_id -o archived.html
~~~

报告生成需要原清单和 MCAP。归档模式读取已结束的调查，重新预检并比对快照、引用与诊断，不再请求模型。若原始录制不在手边，仍可用 replay 查看存档。生成报告成功只表示成功导出，调查终态以 investigation.trace.status 为准。

## 数据与分发

命令加 `--json` 输出[报告契约 v1](../contracts/v1/report.schema.json)，可与 `-o` 同用。浏览器的“导出 JSON”保存相同数据，不受当前视图或筛选影响。

| 字段 | 用途 |
| --- | --- |
| snapshot | 预检、部署声明、时钟、映射和窗口内及历史的标准化证据 |
| investigation | 已发布的决定、模型标识、预算、工具回执与事件 |
| diagnosis | 通过校验的规则解释与完整证据引用。未发布决定时为空 |

报告沿用预检的 10,000 条映射消息上限，过大时缩短时间窗。页面以文本节点显示输入，内容安全策略只允许随包脚本与样式的指定摘要。报告包含话题名、目标标识、配置和遥测摘要，导出前请核对数据授权。文件没有数字签名，跨信任边界时请使用可信的安装包和录制重新生成。

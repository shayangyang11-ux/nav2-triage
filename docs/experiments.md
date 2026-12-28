# NT-014-A / B1 / B2 / B3 · 从工单执行扫描时效实验与对照

用已经完成的调查复核一个具体问题。扫描的消息时间戳超过配置阈值时，录制端最近还收到过消息吗？

## 查看演示

**交互工作台**　Windows 双击 `start-experiment-demo.cmd`，打开终端显示的本地网址并登录，进入 A03 工单 → 实验验证。已有一条完成的实验。点击「新建实验」后可按 10、20、50 ms 三种步长预览。核对时间窗、阈值、限额和摘要，点「批准并入队」保存计划。点「启动实验」才会派发。使用下方源码命令生成演示后，可运行 `nav2-triage serve --db runs/timing-demo/workbench.sqlite --port 8767` 进入同一界面。

历史记录随所选调查变化，展示最近 20 份和全部未结束的实验。更早的实验可以通过已保存的详情链接或命令行 ID 回查。只有最新资料的最新完成调查可以创建计划。批准后的实验使用冻结的旧输入，即使工单后来发生变更，页面仍允许继续并提示版本差异。运行中可取消。服务异常退出后，点「核对中断」确认原执行器已释放工作锁，再点「恢复实验」。刷新、重连、核对中断都不会自动派发。

**台账位置**　dev24 工作台在工单数据库完整文件名后附加 `.experiments.sqlite`。例如 workbench.sqlite 对应 workbench.sqlite.experiments.sqlite。停服备份时一并保存工单库、.assets 和实验库。此前演示生成的 experiments.sqlite 可继续用 CLI 查看。工作台不会自动搜索或合并同目录的其他台账。

Windows 免安装包解压后双击 `start-field-demo.cmd`。源码环境安装项目后可执行以下命令，输出目录必须是新目录。

~~~sh
python -I -B -X utf8 scripts/accept_capture.py --output runs/timing-demo
~~~

打开输出目录中的 `experiment.html`。演示使用合成工单，包含 14 条扫描数据。配置阈值为 500 ms，事件窗口从录制时间 1600 ms 开始。按 10 ms 步长检查 81 次。首个超过阈值的检查点是 1920 ms，距窗口起点 320 ms。49 个超时检查点均有近期到达的记录。可继续核查扫描时间戳更新、时钟同步和转发延迟。录制端的时间不代表控制器接收时间。

`incident.html` 是原工单的调查结果，`site-review.html` 记录现场验收缺口。实验只验证时间假设，不证明实车故障、修复有效性或 Nav2 行为。不会改写调查结论。

## NT-014-B3 · 假设复核

进入已完成实验的「假设复核」，查看重复时间戳能否解释原调查中监控事件时的扫描超时。使用「查看监控事件」「查看事件前扫描」「查看上一条扫描」进入同一调查的证据时间轴。点击「进入人工复核」只切换页面，不提交意见。回到原实验仍使用批准时的输入。命令行用 experiment.json 中的 experiment_id 替换 ID。

~~~sh
nav2-triage experiment feedback ID --ledger runs/timing-demo/workbench.sqlite.experiments.sqlite --json
~~~

输出符合 [hypothesis-review/v1](../contracts/v1/hypothesis-review.schema.json)。演示同步生成 hypothesis-review.json。计划摘要覆盖原调查中的 invalid source 监控事件、相邻扫描引用、消息年龄、时效状态、时间对齐容差与扫描历史信号。仅在原调查已报告 repeated_stamp 时标记为原调查线索，其他情况标为实验追加假设。dev26 及更早的台账保持原摘要，缺少事件依据时保留窗口对照并返回证据不足。不会从更新后的工单补写旧记录。

复核使用监控事件的录制时刻和严格早于该时刻的最近扫描，保留原阈值及容差。时间模型的检查点若没有在事件发生前或同刻观测到这条扫描的超时，不能用其他时间段的统计代替。A03 的事件在窗口内 +395 ms，最近一次到达在 +380 ms。按事件原时刻计算，消息年龄为 585 ms，调整重复时间戳后为 85 ms。阈值为 500 ms，原调查的对齐容差为 50 ms。

| 结果 | 判断依据 |
|---|---|
| 支持 | 事件前同一条扫描在网格上超时。推演后事件时恢复有效且超出容差带，窗口超时消失，只有重复这一类超时，断流对照仍触发 |
| 部分支持 | 消息年龄降低，但仍超时、接近阈值或窗口存在其他现象 |
| 冲突 | 事件时原扫描有效，或事件前最后一条时间戳已推进，调整其他重复记录不能改变该时刻的消息年龄 |
| 证据不足 | 缺少可比监控事件或历史、原时效不确定、发生时间回退、断流对照未覆盖超时或检查点未捕获对应事件 |

复核只评估这个具体的时间假设。即使得到支持，仍应检查其他启用的观测源和坐标变换。结果引用原调查、实验 ID、计划摘要、两个对照结果的摘要。复核由本地规则从已核验回执按需重建，重启后无需重新执行实验。每次只做一步，停在 await_operator。禁止自动派发、覆盖调查决策或直接结案。不会调用大模型。

## NT-014-B2 · 超时现象分解

在实验结果的曲线下查看超时现象。每类给出检查点总数、连续段数和首个检查点的读数。检查时消息年龄等于到达时消息年龄加上距上次到达的时间。偏移从事件窗口起点计算。演示的 49 个超时检查点连续出现，首个在 +320 ms。当时消息已到达 40 ms，到达时消息年龄 470 ms，检查时为 510 ms。

~~~sh
nav2-triage experiment patterns ID --ledger runs/timing-demo/workbench.sqlite.experiments.sqlite --json
~~~

输出符合 [timing-patterns/v1](../contracts/v1/timing-patterns.schema.json)。演示生成 timing-patterns.json，较早版本的完整台账也可直接重算，无须改写回执或重新派发。只对消息年龄严格超过阈值的检查点分组。按以下优先级选取唯一一行，按首次出现顺序输出。窗口内可以有多类。正常检查点或类别切换会打断连续段。

| 现象 | 录制侧依据 | 建议核查 |
|---|---|---|
| 录制到达中断 | 距最新到达严格超过阈值 | 发布、订阅、录制完整性 |
| 时间戳回退 | 曾回退且尚未超过回退前的最高值 | 时钟跳变、乱序、设备重启 |
| 时间戳重复 | 与紧邻前一条的时间戳相同 | 源端时间戳与转发记录 |
| 到达时已超时 | 时间戳推进，录制到达时年龄已严格超过阈值 | 时钟差、排队与传输延迟 |
| 证据不足 | 缺少前一条消息，或消息到达后才过期且无其他可区分现象 | 扩大历史窗口、检查发布周期 |

比较相邻消息时包括窗口前历史和检查点之间的所有到达。归类只针对每个检查点最新的一条消息。短于步长的异常可能未被采到。所有分组总数和到达中断数必须与原实验回执一致。录制存在间隙不证明传感器停机，到达时已经过期也无法单独证明网络延迟。计数不用于判定故障次数或实车修复。

演示目录还包含 timing-controls.html。四组独立合成输入使用相同的 7 个检查点、20 ms 阈值和 10 ms 步长，均在第 130 ms 首次超时，各有 4 个超时检查点。前三组分别为重复、到达时已超时和录制到达中断。第四组按时间顺序出现 2 个重复、1 个中断、1 个到达时已超时。样例使用随包计算程序，不计入工单或现场验收。

## NT-014-B1 · 重复时间戳对照

在完成的实验下查看四组对照。命令行可将 ID 替换为 experiment.json 中的 experiment_id。

~~~sh
nav2-triage experiment compare ID --ledger runs/timing-demo/workbench.sqlite.experiments.sqlite --json
~~~

输出符合 [repeat-control/v1](../contracts/v1/repeat-control.schema.json)。演示同时生成 repeat-control.json。结果由当前版本在读取时从冻结输入推导，关联原计划摘要和推演副本摘要。无须迁移 dev24 台账，不重跑工作进程，不新增审批或改写原回执。只有成功完成且结果和输入摘要可复核的实验才会生成对照。Agent 的 inspect_repeat_control 仅提供受限计数和判断，不提供原始记录或派发能力。

| 输入 | 变化 | 合成演示超时检查点 |
|---|---|---|
| 原始记录 | 按原时刻和阈值复算并核对回执 | 49 / 81 |
| 调整重复时间戳 | 仅在副本中让连续相同的时间戳跟随录制到达时间推进，保留该段首条的观测时差 | 0 / 81 |
| 正常对照 | 每个检查点恰好有一条同刻的新消息 | 0 / 81 |
| 断流对照 | 仅窗口起点有一条新消息，后续无消息 | 30 / 81 |

四组使用相同窗口、步长和严格大于阈值的判据。先纳入检查点同刻的到达。重复记录按原始相邻时间戳识别，包含窗口前历史。若该段首条到达和消息时间分别为 L 和 H，则后续重复项在到达 t 时使用 H + (t − L)。不变更其他项。比较保留到达超时计数。检查点数不等于故障次数。

原始超时未复现、没有重复、时间回退、窗口太短导致断流无法超时均单独提示。其余情况区分超时未减少、部分减少、全部消失。数值减少只说明判定对时间戳的敏感性。原始内容可能确实陈旧，不能据此重写车端消息时间或放宽保护阈值。请结合源端与转发记录复核。合成对照不代表 Nav2 已执行或已验证修复。

## 先检查环境和计划

dev23 的演示额外保存 experiment-environment.json、experiment-proposal.json 和 experiment-brief.json。分别记录环境自检、执行前的计划摘要和执行后的只读工具结果。命令行可独立运行。

~~~sh
nav2-triage experiment environment --json
nav2-triage experiment preview runs/timing-demo/experiment-request.json --db runs/timing-demo/workbench.sqlite --json
~~~

environment 用两个人工时间点启动随包计算程序，核对返回结果，不需要工单或模型。成功表明当次启动路径可用。preview 读取并复核已有工单，不启动实验，不创建台账。请保存返回的 plan_sha256。如按预览结果提交，请在 submit 后附加 `--expect-plan 预览返回的64位摘要`，不匹配会拒绝入队。省略该参数时直接提交当前计划。它是并发变更检查，不能替代操作员身份认证。

## 操作一条实验

新建[请求](../contracts/v1/experiment-request.schema.json)，可从上面演示生成的 experiment-request.json 开始。使用 case show 返回的工单 ID、当前工单版本和当前资料的最新完成调查 ID。模板固定为 scan_freshness/v1。可选步长为 10、20、50 ms。不能通过请求指定脚本、命令、网络、目录、镜像或覆盖超时阈值。

~~~sh
nav2-triage experiment submit runs/timing-demo/experiment-request.json --db runs/timing-demo/workbench.sqlite --ledger runs/timing-demo/workbench.sqlite.experiments.sqlite --key review-02 --json
nav2-triage experiment pending --ledger runs/timing-demo/workbench.sqlite.experiments.sqlite
~~~

将以下命令中的 ID 替换为上一步返回的 experiment_id。免安装包将命令开头的 nav2-triage 换成 `runtime\python.exe -I -B -X utf8 -c "from nav2_triage.bootstrap import main; raise SystemExit(main())"`。

~~~sh
nav2-triage experiment run ID --ledger runs/timing-demo/workbench.sqlite.experiments.sqlite
nav2-triage experiment status ID --ledger runs/timing-demo/workbench.sqlite.experiments.sqlite --json
nav2-triage experiment brief ID --ledger runs/timing-demo/workbench.sqlite.experiments.sqlite --json
nav2-triage experiment report ID --ledger runs/timing-demo/workbench.sqlite.experiments.sqlite -o runs/timing-demo/review-02.html
~~~

- 提交时校验工单资料、归档调查、观测映射、时钟、阈值和窗口起点的历史覆盖。按原始时间排序的输入须严格递增，允许消息时间戳重复或回退，拒绝晚于录制时间的时间戳。同键同计划返回原实验，异计划拒绝。提交后冻结，后续工单变更不会修改实验。
- 同一独立台账允许 64 个未结束实验和 1 个执行者。只在 run 时派发。终态重复执行返回原[回执](../contracts/v1/experiment.schema.json)。用 pending 找回未结束的实验 ID。请保留台账及其锁文件，不要在执行时移动或替换它们。
- 取消用 `experiment cancel ID --ledger ...`。执行中先记 cancelling，工作进程回收后记 cancelled。取消先提交则丢弃迟到结果。Ctrl+C 可将任务标记为 interrupted。异常退出时在确认原执行者已退出后用 `experiment recover ID --ledger ...` 核对状态。它只处置失去执行者的任务，不能抢占存活执行者。仅对 interrupted 使用 `experiment run ID --resume --ledger ...` 从冻结输入重新计算，累计最多两次尝试。超时和失败为终态。重试须重新提交新键。
- 返回码 0 表示命令正常，仍需读取状态。1 表示取消中、已取消或中断，2 表示输入错误，3 表示执行、超时或存储失败。工单库和实验库应使用不同本地文件。台账含时间数据与关联编号，分享前请审查。

## 网页和脚本同时操作一个实验

例如脚本读到了排队中的实验，工程师随后在网页中取消了它。脚本可以在启动时携带已审核的计划摘要和事件数。服务在台账写事务内同时检查这两项。旧请求会收到 `stale_experiment`，不会启动执行器。

下面的 PowerShell 示例只对仍在排队的实验执行一次启动。请把 `ID` 替换为已批准的实验编号。

~~~powershell
$ledger = "runs/timing-demo/workbench.sqlite.experiments.sqlite"
$experimentId = "ID"
$json = nav2-triage experiment status $experimentId --ledger $ledger --json
if ($LASTEXITCODE -ne 0) { throw "请先核对实验编号与台账状态" }
$observed = $json | ConvertFrom-Json
if ($observed.status -ne "queued") { throw "该实验已不在队列中" }
nav2-triage experiment run $experimentId --ledger $ledger --expect-plan $observed.plan_sha256 --expect-sequence $observed.events.Count --json
~~~

- `run`、`run --resume`、`recover` 和 `cancel` 可同时传入这两个选项。都省略时保留原命令行为，单独传入一项会返回 `usage`。提交新计划的 `submit --expect-plan` 用法不变。
- `--expect-sequence` 取该实验的事件总数，和工单版本、执行次数无关。计划摘要不一致返回 `plan_changed`。两种冲突的命令行退出码均为 2。遇到冲突先复核最新回执，避免自动刷新后重发。
- 网页始终携带这两项。实验详情返回 `operations` 和 `attempt_limit`，界面按服务端返回值显示操作。中断后用尽尝试次数时仅可取消。核对中断仍需取得执行锁。

## 计算和执行边界

按左闭右开事件窗采样。每个检查点先纳入同时刻到达的扫描，再用当前时刻减去最近消息的头时间戳。严格大于阈值才算超时。若距最近录制到达也超过同一阈值，计入 arrival_gap_ticks，否则计入 recent_arrival_stale_ticks。计数按检查点统计，不等于丢包数或独立故障次数。主进程按到达区间重新计算计数、峰值和首次超时，核对后才发布结果。

本地适配器只执行随包交付的可信 Python 计算程序。每次派发和恢复前检查平台、架构、解释器版本、解释器文件摘要、执行器和监督代码摘要。Windows 的解释器摘要还覆盖对应的 Python DLL。旧版已完成回执可读，未执行的旧计划需要重新预览和提交。环境摘要未覆盖所有共享库和标准库文件。

计算进程使用空临时目录、受限环境和标准流。管道只传时间数值，最多 4096 条扫描、30000 个检查点、256 KiB 输入、512 字节结果。墙钟预算为 5 秒。启动、系统调用阻塞和清理耗时可能超出预算。强制退出可能留下空临时目录。

| 本地后端 | 限额和回收 |
|---|---|
| Windows | [Job Object](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_limit_information) 设定单进程、128 MiB 提交内存、2 秒用户态 CPU 时间和最后一个句柄关闭时终止。设置、回读和分配成功后才传入实验数据 |
| Linux | 计算程序读取输入前设置 [rlimit](https://docs.python.org/3/library/resource.html)，最多 128 MiB 虚拟地址空间、2 秒 CPU 时间，禁止普通文件增长和生成 core。通过 [PR_SET_PDEATHSIG](https://man7.org/linux/man-pages/man2/PR_SET_PDEATHSIG.2const.html) 绑定启动线程并复查父进程编号。未设置独立 PID 命名空间 |

若限额初始化失败，任务停止并记录 sandbox_unavailable。禁止自动降级为无限额执行。独立后端的内存和 CPU 口径不同。操作系统直接终止计算进程时可能只能记录 worker_error 或 invalid_output。自检和正常运行不代表已实测资源耗尽情形。

## Agent 权限

实验阶段使用独立的 Harness 工具注册表，原有导航调查可继续回放。应用层 experiment_registry 接收已冻结的数据和可选的回执。只返回当前快照的 Scope 和 Registry。工具回调只持有白名单字段，无台账、执行器和文件路径。应用端 review 通过 run_batch 校验作用域、权限、工具次数和返回大小。preview 和 brief 都使用这条路径。

- inspect_execution_limits 显示限额和派发权限。
- inspect_repeat_control 返回重复时间戳推演和合成对照的汇总。
- inspect_timing_patterns 仅返回超时总数、五类计数和根因未经确认的标记。
- inspect_hypothesis_review 仅返回假设来源、判据、数值摘要、建议与停止条件，不包含工单号、证据引用或绝对事件时间。以上三项分析只对已完成的实验可用。完成回执最多使用五个只读工具，每批不超过两个，权限复检失败则不返回部分结果。
- preview_scan_freshness 显示扫描数量、阈值、步长和预计计算量。
- inspect_timing_result 显示状态和已核验的汇总计数。状态变化会改变作用域。

Agent 不具备入队、运行、取消、重试、改写策略或访问其他工单的工具。操作员通过本机 CLI 派发。拥有本机账户权限的程序仍可直接运行 CLI。独立的 [环境自检契约](../contracts/v1/experiment-environment.schema.json) 和 [工具摘要契约](../contracts/v1/experiment-review.schema.json) 随包提供。

当前信任本机安装目录、解释器和台账。摘要用于一致性校验。Python 审计钩子不提供内核级权限隔离。禁止把此适配器用作任意代码执行器。未接入付费模型、真实 ROS 网络或设备。后续 ROS 2 / Nav2 / Gazebo 适配器仍需独立镜像、网络与挂载隔离、硬性 CPU 和内存限额及整个进程组回收。

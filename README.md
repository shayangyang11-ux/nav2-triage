# Nav2 Triage

**移动机器人导航故障调查与回归验证工作台** · ROS 2 Nav2 incident investigation and regression testing

[MIT](LICENSE) · [架构](docs/architecture.md) · [开发路线](docs/roadmap.md) · [贡献指南](CONTRIBUTING.md) · [CI 配置模板（尚未启用）](docs/ci.yml)

**开发预览版 · 0.1.0.dev65**　机器人在导航中突然停车，工程师需要判断哪一段最先改变了速度指令，停车保护是否正常，以及修复会不会引入新的风险。Nav2 Triage 把 ROS 2 MCAP、监控参数、Git 源码和仿真回执放在同一张工单里。受限 Agent 提出调查步骤，宿主核对工具权限、预算和证据引用，工程师审核隔离补丁。

![过期帧回归对照。左侧比较两次采样的帧龄与停车阈值，右侧列出速度、监控动作和录制摘要](docs/engineering-regression.png)

**一个会被门禁拦下的修复**　发布节点重写时间戳后，过期帧看起来只有 285 ms，低于 500 ms 的停车阈值。仿真中机器人仍以 0.2 m/s 行驶。该版本通过 12 项检查中的 10 项，两个过期帧场景都失败了。[复核这组证据](docs/version-gate.md)

**从同一张工单核对两种解释**　[EA-019 工单演示](docs/case-rehearsal.md)将事件帧、部署读回、发布端源码和隔离回归关联。可在加入冲突读回后查看调查为何暂停，也可以将下一项核查带入人工复核。

## 从源码试用

需要 Git、uv 和 Node.js 24。下列命令使用 Python 3.12、合成工单和三组已录制的仿真结果。离线调查无需 ROS、车辆或模型密钥。

~~~sh
git clone https://github.com/shayangyang11-ux/nav2-triage.git
cd nav2-triage
uv sync --locked --python 3.12
npm --prefix web ci --ignore-scripts
uv run --locked python scripts/export_openapi.py
npm --prefix web run typegen
npm --prefix web run build
~~~

Windows 双击 [start-investigation.cmd](start-investigation.cmd)。旧演示仍可通过 [start-engineering.cmd](start-engineering.cmd) 打开。Linux 或 macOS 可在项目根目录执行以下命令，首次运行时创建演示目录。

~~~sh
uv run --locked python -m scripts.engineering_catalog --demo --output runs/source-review
NAV2_TRIAGE_ENGINEERING=runs/source-review/project.json uv run --locked nav2-triage serve --db runs/source-review/desk.sqlite --port 8766
~~~

打开终端给出的本地地址，输入一次性启动码，选择 AMR-01 工单中的「修复与回归」。点击「加入冲突读回」核对两份提交声明。返回工单证据，生成隔离补丁后，选中 `retime_v2` 并勾选「只看未通过」。[完整演示步骤](docs/case-rehearsal.md)

![同一停车事件加入冲突读回后，工作台保留录制证据并停止源码追踪](docs/source-conflict.png)

**验证范围**　已在本机完成三个预登记发布节点共 36 组隔离仿真。示例使用合成输入与单刚体模型。独立跨机复跑、现场工程补丁和实车验收仍待完成。工作台不自动合并代码或部署到设备。

## 按场景查看功能

**手头没有机器人也能做一次真实录制预检。** [EA-009 公开数据复核指南](docs/edge-preflight.md)使用 ROSBOT PLUS 的三段 ROS 2 录制，逐段对照记录时间、扫描消息头和里程计。报告可调整事后窗口，查看哪些片段可能漏掉下一帧。支持替换为自己的单文件 DB3，无需运行 ROS。

**扫描消失时，其他传感器还在更新吗？** 运行预检时加 `--investigate`，打开 [EA-010 多传感器调查](docs/edge-investigation.md)生成的 `investigation.html`。用室外录制的起始行号 `3461` 和 `90123` 对比两段超过 20 秒的扫描空档。前者与里程计长空档重叠，后者期间仍有 553 条里程计消息。

**空档后，扫描记录是否突然密集？** 在室内基础录制中对比 `47` 和 `323`。加 `--compare-policy` 可复跑[三种取证策略](docs/edge-investigation.md#ea-011-按证据选择检查)。公开录制的 246 个区间中，按证据选择比单条时钟规则少执行 12 次工具检查。结论一致，尚无根因准确率或人工节时证据。

**同样是过期帧停车，应该查适配器还是上游？** [EA-012 跨来源调查](docs/stop-comparison.md)对照 12 组 Nav2 和 Gazebo 录制。第 0、4 组的下游观测一致，只有核对入口时间戳才能区分。报告支持复查遮掉关键证据时的补采决定、冲突来源和增强规则对照。

**修复误停以后，真正过期的帧还能触发保护吗？** [EA-013 修复反例调查](docs/patch-inquiry.md)把源码改动与两种时序下的保护响应对齐。运行 `python -m scripts.investigate_patch --output runs/patch-inquiry` 查看三版发布节点的对照。示例包含两版已知回归，生成报告后预期退出码为 1。

**只有两次复现机会，先测哪种输入？** [EA-014 有限预算调查](docs/probe-benchmark.md)比较固定输入、源码分支规则和可选的模型策略。运行 `python -m scripts.compare_probes --output runs/probes` 查看四例合成工单的离线对照。两例源码相同但运行开关不同。分支规则在本组已检出全部三个故障，暂未证明需要引入大模型。

**仓库里搜到了缓存代码，发布器真的调用它吗？** [EA-015 跨文件停车调查](docs/project-inquiry.md)从工单录制的重复帧出发，复算启动参数覆盖的影响，并沿指定 Git 版本的导入关系追到实际引用的辅助函数。支持未登记的本地工程。示例只改一行导入，下一步取证建议随之改变。

**最多再查两份记录，怎样区分七种时间戳行为？** [EA-016 主动取证](docs/stamp-investigation.md)按不同假设预测各次实验的末帧时间戳，选择最能区分解释的记录，最后用其余记录反查。运行 `python -m scripts.compare_stamps --output runs/stamp-review` 可离线比较增强规则与两步前瞻。另支持绑定本地 Git 提交的配对观测输入。

**七种规则都解释不了时怎么办？** [EA-017 开放式故障假设验证](docs/open-discovery.md)从两个模块推导新公式，检查引用位置，并用未公开给提案方的观测寻找反例。运行 `python -m scripts.discover_stamps --output runs/discovery` 即可离线查看三种新行为、一组正常对照和一组推翻初判的反例。

**只给症状，能在 Nav2 源码里找到问题吗？** [EA-018 历史修复定位](docs/upstream-location.md)把三个真实上游修复的文件选择、行号与待验证假设分开复核。单轮中模型两次找到改动附近，另一次漏选关键文件。报告保留规则对照和独立算例。

**NT-014-B3 · 假设复核**　在「实验验证」查看重复时间戳是否能解释监控事件时的扫描超时。点击事件与相邻扫描回查原始证据，再转入人工复核。保留原调查和台账，缺少监控事件时明确提示证据不足。[判据与使用说明](docs/experiments.md)

**NT-014-B2 · 超时现象分解**　在实验结果中查看哪些检查点出现时间戳重复、到达时已超时、录制到达中断或时间回退。证据不足时保留未判定项。演示目录的 timing-controls.html 用四组超时数量相同的输入检验区分能力。[查看判据与命令](docs/experiments.md)

**NT-014-B1 · 扫描时效对照**　已完成的实验可对比原始记录、调整重复时间戳的副本、正常输入和断流输入。沿用冻结计划与阈值，保留旧台账。结果只复核时间假设，不自动修改配置或派发实验。

**扫描中断自动留证**　[从异常触发到工单调查](docs/edge-timing.md)。可选的接收间隔检查在扫描停止到达时保留证据。使用走廊仿真标记对比漏报、误报与时间窗覆盖。

**同一任务发生多次异常时，能留下几段可用证据？**　[离线多段留证演示](docs/edge-retention.md)附两份 Gazebo 录制。运行 `uv run --locked python -m scripts.retain_edge --demo --workbench --output runs/edge-demo`，打开 `runs/edge-demo/index.html` 对照事件和留存片段。无需 ROS 环境或模型密钥。

**轻量模型能提前报警吗？**　运行 `uv run --locked python -m scripts.compare_edge --demo --output runs/edge-shadow`，打开 `runs/edge-shadow/index.html`。可逐段比较[固定规则与轻量分类器](docs/edge-shadow.md)在冻结、断流和正常低频扫描下的表现。两个检测器使用各自的留证预算，模型不会修改现场采集。

**推理进程卡住时能否保住现场证据？**　运行 `uv run --locked python -m scripts.run_edge --demo --output runs/edge-runtime`，打开 `runs/edge-runtime/runtime.html`，查看队列峰值、进程内存、往返延迟与规则片段。[进程隔离与过载演示](docs/edge-runtime.md)还提供无需 ROS 的设备自检入口。

**设备告警对应哪张工单？**　运行 `uv run --locked python -m scripts.edge_station --demo --output runs/device-review`，打开 `runs/device-review/index.html` 查看传感器、推理健康、告警时间和 NT 调查。[ROS 2 只读接入](docs/edge-device.md)支持按任务角色映射不同命名空间，默认不开启推理。

**部署到采集设备**　运行 `uv run --locked python -m scripts.build_edge --output runs/release/edge.pyz` 生成单文件程序。按[设备注册与运行管理](docs/edge-service.md)核对摘要、绑定本地策略、执行一次性任务，并通过本机或已有 SSH 连接查看采集状态。

**候选模型能否进入实车评审？**　运行 `uv run --locked python -m scripts.edge_dataset evaluate --demo --output runs/model-review`，打开 `runs/model-review/index.html`，逐段对照规则、当前模型和候选模型。仿真样例会被实车证据要求拦下。[导入工单、独立标注与复评](docs/edge-dataset.md)

**出现场前，先检查能否留下异常恢复时的第一帧。**　[设备适配验证](docs/edge-bench.md)用同一组时序检查采集窗口和推理进程。只收到两帧扫描就发生断流时，两版模型均漏报。按已知周期配置的规则在这组测试中发现了全部五次异常。现场保留规则和完整启动录制。

**同一录制的配置差异**　[比较工单快照与外部 YAML](docs/configuration.md#同一录制对照两版配置)。列出字段来源、行号、监测范围和停车解释的变化。支持 HTML 与 JSON。

**从工单追到 Git 提交**　[对照工程版本](docs/configuration.md#从工单追到-git-提交)。核对基线 YAML 和工单快照，查看候选提交的配置与选定源码变更。可用两版源码摘要核对已有的扫描适配器实验。

**追查启动参数覆盖**　[从启动文件追到参数来源](docs/configuration.md#从启动文件追到参数来源)。按完整节点名读取同一 Git 提交内的 Python 或 XML 启动声明，列出参数文件、内联覆盖与源级继承，和工单快照一起核查。

**核查节点实测值**　[对照工单、启动声明和节点读回](docs/configuration.md#对照运行时读数)。从本地样例重现同一版本用不同入口启动时的参数差异。可选用独立的 Jazzy 只读采集器生成快照。

**判断是否值得尝试修复**　[离线复核四种处理结果](docs/repair-advice.md)。给 `launch-trace` 加上 `--advice`，查看时间戳修复假设、原始扫描证据、保护变更和待补采项。不会改动被查工程。

**从停车证据定位发布代码**　[复跑源码修改规划](docs/repair-plan.md)。给 `launch-trace` 加上 `--plan-source src/scan_bridge.py`，在固定 Git 提交中核对 Python 发布节点、话题、时间戳赋值与发布行。报告列出单行复核范围、待确认条件和回归要求。

**审核隔离补丁**　[生成差异并演练撤回](docs/repair-patch.md)。给源码规划增加 `--patch-workspace`，在独立目录检查首帧缓存覆盖问题。用 `patch-review` 查看当前副本、批准离线试验、拒绝或撤回。原工程保持不变。

**验证补丁的实际效果**　[运行发布节点回归](docs/patch-regression.md)。对两个版本的 ROS 2 扫描发布节点输入相同消息，在 Nav2 与 Gazebo 中验证原版停车、候选恢复以及四类对照。独立合成示例与已审核工作区使用不同的回执标识。

**把故障变成回归用例**　[生成、交接和复跑测试草案](docs/regression-case.md)。运行 `python -m scripts.regression_case verify examples/regression/bridge --demo --output runs/bridge-ci` 即可离线核对 12 份录制并生成 HTML 和 JUnit。用 `run` 在隔离环境中重新采集。

**检查后续版本是否破坏停车保护**　[跨版本回归门禁](docs/version-gate.md) 对照历史修复与新候选，核对帧龄、速度和实际停车原因。可离线复核三份合成仿真记录，覆盖正常转发、首帧冻结和过期帧被重新计时。

**从工单审查修复与回归**　Windows 源码环境双击 `start-engineering.cmd`，打开 AMR-01 工单的「修复与回归」。[工作台操作说明](docs/engineering-workbench.md)涵盖补丁生成、事件回查、人工审核、失败项筛选与版本对照。

**规划评测与参数追溯**　[复用双轮录制对照本地规则和云模型](docs/navigation-replay.md)，比较决策、引用、耗时和费用。在单轮报告中核对参数生成位置、节点回读和执行器版本。

**Agent 实验规划**　[按证据规划导航实验](docs/navigation-planner.md)。在已完成的时效实验中选择「批准离线规划」，查看假设选择、对照参数决策、补采建议及导出记录。默认不调用云端。

**双轮导航对照**　运行 [导航实验台](docs/navigation-campaign.md) 的 `start-navigation-lab.cmd`。工作台从已复核的工单提出阈值对照，人工批准后执行两轮仿真并比较停车响应。

**复现导航停车**　使用 [走廊导航实验](docs/navigation-bench.md) 检查扫描时间戳冻结和断流。解压后双击 `start-navigation.cmd`，或将工作台导出的计划拖到启动器上。

**运行 Nav2 与 Gazebo 实验**　准备好 Ubuntu 24.04 和 ROS 2 Jazzy 后，使用 [Jazzy 实验台](docs/jazzy-bench.md) 在隔离网络内跑真实 Collision Monitor，核对 MCAP 输出与仿真刚体位移。

**验证一项修复**　使用 [扫描适配器修复验证](docs/jazzy-bench.md#扫描适配器修复验证) 在相同输入下运行两版模拟适配器，检查恢复通行后断流、过期帧和障碍物是否仍触发停车。可离线复核代码差异、输入、录制与运动记录。

**复核仿真录制**　双击 `start-simulation-review.cmd` 查看 8 份合成 MCAP 的 16 个检查点。支持[导出实验计划和跨环境复跑](docs/simulation.md)。

**检查扫描时效回归**　双击 `start-regression.cmd` 或使用[回归命令](docs/regression.md)，重跑六个合成案例。离线报告显示调整前后超时数和必须保留的断流、迟到现象。

**体验实验工作台**　解压 Windows 免安装包后双击 `start-experiment-demo.cmd`，按终端提示登录，进入 A03 工单的「实验验证」。查看消息年龄与到达间隔，或用不同步长提交新的[扫描时效实验](docs/experiments.md)。演示仅使用合成数据。

面向收到停车工单的 AMR 导航开发者。准备一份 MCAP、话题映射、事发时的部署信息和时间窗，就可以检查信号覆盖、时钟可比性及停车前后的速度变化。后续计划接入在线只读采集和隔离仿真。

## 接入一台 Linux 机器人

从源码目录复制 [inventory.py](edge/inventory.py) 到设备，在旧系统执行 `python3 inventory.py lab-01 -o before.json`。将文件带回工作站后运行 `uv run --locked nav2-triage device-check before.json`。可按[设备盘点与接入检查](docs/inventory.md)对比换机前后的 USB 位置与串口，核对独立声明的 ROS 2 控制链。此阶段不发运动指令，不录制消息。

ROS 2 驱动已启动时，可按[驱动接入检查](docs/drivers.md)确认底盘订阅者、里程计发布者和传感器接口。也可用源码内的合成快照离线运行 `uv run --locked nav2-triage driver-check examples/drivers/ipc-snapshot.json examples/drivers/ipc.json`。可选的 Docker Compose 自检独立于日常开发环境。

导航节点启动后，使用[控制链检查](docs/graph.md)逐段确认发布者、订阅者、类型及 QoS。源码目录运行 `uv run --locked python scripts/check_ros_matrix.py --offline --output runs/graph-demo` 可对照正常与中断场景，不需要 Docker。

准备现场采集时，用 [collector-prepare](docs/collector.md) 对照设备目标和独立白名单生成限时、限量的 MCAP 任务。车端独立运行[采集进程](docs/recorder.md)。在源码根目录运行 `uv run --locked python -m scripts.replay_collector --output runs/replay-demo` 可离线重写合成 MCAP 并回读，实车录制仍待验证。

运行 `uv run --locked nav2-triage collector-quality runs/replay-demo` [复核采集质量](docs/quality.md)。示例中雷达话题保持 10 Hz，但第 6 至 15 条消息时间戳相同。命令返回 1 提示复核。

需要捕捉偶发异常时，运行 `uv run --locked python -m scripts.replay_collector --window --output runs/window-demo` 验证[故障前后窗口与磁盘预算](docs/retention.md)。采集端支持手动标记和按指定角色的时间戳重复触发。

用 `uv run --locked python -m scripts.replay_interruption --output runs/crash-demo` 演练[采集中断与 MCAP 恢复](docs/recovery.md)。演练只中断独立合成回放进程，并验证恢复副本中的原始消息。

用 `uv run --locked nav2-triage collector-export runs/window-demo --target examples/collector/target.json -o runs/window.zip` 导出[标准化采集证据包](docs/bundles.md)。接收方用 `uv run --locked nav2-triage collector-verify runs/window.zip` 离线核对任务、质量信息和 MCAP。

当前源码支持在「新建工单 → 采集证据包」直接[导入 ZIP 并调查](docs/capture-import.md)。可在人工复核后下载补采单，再将关联的录制追加到原工单。恢复来源和质量提示随资料版本及离线报告保留。

运行 `uv run --locked python -m scripts.replay_field --output runs/field-demo` 可生成[事件窗口与运动对照演示](docs/field-review.md)。合成样例包含导航状态和独立标注，工作台可回查停车时刻的里程计记录。

双击 `start-field-demo.cmd` 或运行 `python -I -B -X utf8 scripts/accept_capture.py --output runs/site-demo`，对照调查报告与[现场验收复核](docs/site-acceptance.md)。合成工单验证软件流程，实车符合条件数保持为 0。

同一演示会生成 [NT-014-A 离线扫描时效实验](docs/experiments.md)。打开 `experiment.html` 对照消息时间戳和录制到达时间。实验独立排队、取消和恢复，结果仅用于复核时间假设。Gazebo 仿真与实车验证另行进行。

执行 `nav2-triage experiment environment --json` 检查本地限额与启动路径。dev23 支持预览计划、核对摘要后入队、从 Agent 只读工具查看结果。演示目录中的 experiment-brief.json 包含工具摘要。

## 快速演示

Windows x64 免安装包或已安装依赖的源码工作区可双击 `start-demo.cmd`。打开终端显示的本机网址，输入一次性启动码，进入 AMR-01 合成工单。在「版本对照」回查两次调查的原始记录，在「人工复核」检查五项补采结果。日常工单使用独立的 `start-workbench.cmd`。

[故障演练与验收条件](docs/acceptance.md) · [工作台说明](docs/workbench.md)

## 在浏览器中调查一次停车

按[启动与构建说明](docs/workbench.md)安装或使用当前试用包。启动本地工作台后，导入 `examples/investigation/tf.json` 和同目录的 `tf.mcap`。开始调查，点选底盘输出归零的采样，复制证据链接，刷新后回查原始字段。Windows 已安装环境也可双击 `start-workbench.cmd`。

进入「人工复核」申请补采，再从同一工单登记 `examples/transforms/covered.json`、`motion.mcap` 和 `shift.yaml`。第二版调查完成后，可从「版本对照」回到两次运行各自的原始记录。示例能说明录制侧变换可计算，节点当时是否查到变换仍需现场证据。旧 v2 或 v3 工作区首次启动须先[备份并升级](docs/service.md)。

~~~sh
uv run --locked nav2-triage serve --db workbench.sqlite
~~~

## 关闭浏览器后如何继续调查？

本地服务支持持久化队列、断线续传、取消和中断恢复。创建演示工单后，按[本地调查服务说明](docs/service.md)通过 API 发起调查。首轮使用离线脚本策略。

~~~sh
uv run --locked nav2-triage case create examples/investigation/tf.json --title "AMR-01 stop" --db service.sqlite
uv run --locked nav2-triage serve --db service.sqlite --upgrade
~~~

## 补采后还能回到上次调查吗？

在新目录生成一张合成工单，打开 `case.json`、`v1.html` 和 `v2.html`。两份清单的事件编号不同。工程师明确关联资料后，可以独立回查每次调查的原始证据。查看[工单操作与旧库迁移](docs/cases.md)。

~~~sh
uv run --locked python scripts/demo_case.py --output runs/case-demo
uv run --locked nav2-triage case list --db runs/case-demo/workbench.sqlite
~~~

## 如何量化调查成本？

在“Agent 轨迹”查看每步候选与实际动作、响应和工具耗时、请求用量及费用。下列命令对照原脚本与动态建议的检查顺序，另行核对串行与双线程的结果。仅使用公开合成录制。查看[测量范围和限制](docs/runtime.md)。

~~~sh
uv run --locked python -m evals --output runs/runtime-demo --followups --runtime-repeats 3
uv run --locked nav2-triage runtime runs/runtime-demo/transforms/covered.json
uv run --locked nav2-triage audit-tools examples/transforms/covered.json --workers 2
~~~

## 工具只剩一次，下一步查什么？

打开报告的“调查决策回放”，在第 6 步比较候选检查和实际选择，再切换到第 7 步查看新增证据。多源工单还可生成现场补采单，区分已映射通道、参数快照中的其他观测源和待确认的话题。查看[决策规则与补采契约](docs/planning.md)。

~~~sh
uv run --locked nav2-triage report examples/transforms/covered.json -o decision.html
uv run --locked nav2-triage capture-plan examples/configuration/multiple.json --json
~~~

## 扫描还很新，日志却报 TF 错误，事发时能算出变换吗？

两份工单使用同一份录制。把目标查询时刻从 1985 ms 改为 1994 ms，就超出了事件前最后一条动态变换的覆盖范围。对照两份报告的“时序变换链”，点击插值两端的记录，检查节点日志与录制数据各自能说明什么。查看[接入方法与原生 tf2 对照](docs/transforms.md)。

~~~sh
uv run --locked nav2-triage transforms examples/transforms/covered.json --json
uv run --locked nav2-triage report examples/transforms/covered.json -o covered.html
uv run --locked nav2-triage report examples/transforms/future.json -o future.html
~~~

## 录制显示保护停车，部署参数支持这个判断吗？

下面两份工单使用同一段 MCAP。第一份快照启用了停车区域，第二份禁用了该区域。系统保留停车边界并标明第二份配置与监测事件的冲突。查看[参数接入和五组对照](docs/configuration.md)。

~~~sh
uv run --locked nav2-triage configuration examples/configuration/protection.json
uv run --locked nav2-triage report examples/configuration/conflict.json -o conflict.html
uv run --locked python -m evals --output runs/parameter-demo --followups
~~~

## 同样是无效观测源，下一步查什么？

以下三例都在导航任务执行中停车。打开报告的“候选原因与证据”，点击记录回到时间轴。第一例有邻近的坐标变换错误，第二例的录制首帧出现在停车请求之后，第三例的扫描时间戳停止推进。单条日志仅作线索。查看[调查架构、证据限制和评估方案](docs/decisions/0003-investigation.md)。

~~~sh
uv run --locked nav2-triage report examples/investigation/tf.json -o tf-lead.html
uv run --locked nav2-triage report examples/investigation/first-frame.json -o first-frame.html
uv run --locked nav2-triage report examples/investigation/stale.json -o repeated-stamp.html
~~~

## 同一份录制，平滑指令为什么消失了？

对照下面两份[控制链清单](docs/control-chains.md)。第一份声明直接输出，第二份声明部署了平滑器但录制缺失。打开报告，点击各环节可定位采样或检查缺口。

~~~sh
uv run --locked nav2-triage report examples/chains/direct.json -o direct.html
uv run --locked nav2-triage report examples/chains/missing.json -o missing.html
~~~

## 先确认设备可以使用哪些检查

使用[设备能力描述](docs/devices.md)声明数据适配器、设备能力和需要的诊断插件。无需硬件或模型即可预览工具范围。绑定录制后，平台还会核对实际证据。当前可执行的领域插件为 Nav2 停车调查。

~~~sh
uv run --locked nav2-triage device-plan examples/devices/amr.json
uv run --locked nav2-triage apply-device examples/motion/ackermann.json examples/devices/amr.json -o examples/motion/demo-device.json
uv run --locked nav2-triage compatibility examples/motion/demo-device.json
~~~

## 接入不同底盘

用[车型配置](docs/motion.md)声明速度分量、反馈来源和厂商字段。差速、滑移转向、全向和阿克曼共用调查流程。以下命令检查一份混用 Twist 和 AckermannDriveStamped 的录制，生成含转角轨迹的报告。

~~~sh
uv run --locked nav2-triage compatibility examples/motion/ackermann.json
uv run --locked nav2-triage report examples/motion/ackermann.json -o steering.html
~~~

## 验证 12 种停车工况

在项目根目录运行 `uv run --locked python -m evals --output runs/trial`，打开 `runs/trial/index.html`。对照 A01 和 U01，检查系统如何区分指令中途消失和整条通道漏录。每次使用新目录。查看[评分方法与结果](docs/evaluation.md)和[试用包说明](docs/quickstart.md)。

## 在浏览器中复核停车

下载[单文件 HTML 示例](examples/incidents/stale.report.html)，在本地打开。选择“判断依据”可核对 585 ms 的扫描年龄，再从对应的 7 条记录跳回信号时间轴。查看[操作指南与数据契约](docs/report.md)。

![Nav2 Triage 离线诊断报告](docs/report-overview.png)

## 运行第一个工单

在项目根目录使用 uv 和 Python 3.12。首次准备环境需要获取依赖，已安装的检查命令可以断网运行。

~~~sh
uv sync --locked --python 3.12
uv run --locked nav2-triage investigate examples/incidents/stale.json
uv run --locked nav2-triage investigate examples/incidents/uncertain.json --json
uv run --locked nav2-triage report examples/incidents/stale.json -o stale.html
~~~

第一份调查经 5 次只读工具执行，在第 6 步提交判断。第二份在核对时钟后提前结束，提出补采申请。查看[完整执行记录](examples/incidents/stale.investigation.json)和[调查运行说明](docs/investigation.md)。确认诊断证据可用以下 PowerShell 命令。

~~~powershell
$cli = ".\.venv\Scripts\nav2-triage.exe"
$case = "examples/incidents/stale.json"
$run = & $cli investigate $case --json | ConvertFrom-Json
$obs = $run.trace.receipts | Where-Object tool -eq "inspect_observation"
& $cli locate $case $obs.result.evidence_ids[0] --run-id $run.trace.run_id --json
~~~

## 可选云端调查

下面两条命令在本机预览目的地、允许字段、预算和确认摘要，不访问模型服务。请先阅读[外发与计费说明](docs/cloud.md)。正式运行需密钥及匹配的 `--approve`。使用 `compare-cloud` 可离线比较两个厂商的报告。现阶段未发布模型能力排名。

~~~sh
uv run --locked nav2-triage cloud examples/incidents/stale.json --provider deepseek
uv run --locked nav2-triage cloud examples/incidents/stale.json --provider qwen
~~~

首轮[真实联调结果](examples/incidents/stale.cloud-comparison.json)保留了两种终态。DeepSeek Flash 完成五项检查并通过校验，Qwen3.7 Plus 因两次引用不全停止。详见[工单与用量记录](docs/cloud.md)。两家各一次，均为公开合成数据。

## 保存并复核调查

通过 `--db` 指定本地 SQLite 文件。省略该参数时仅在内存中运行。以下示例在项目根目录用 PowerShell 创建并回放一次调查。

~~~powershell
$cli = ".\.venv\Scripts\nav2-triage.exe"
$db = ".\triage.sqlite"
$case = "examples/incidents/stale.json"
$run = & $cli investigate $case --db $db --json | ConvertFrom-Json
& $cli history --db $db
& $cli replay $run.trace.run_id --db $db --policy
~~~

进程意外中断后，history 中的 open 记录可以用原清单和运行 ID 继续。已提交的工具回执会复用。具体用法见[恢复、取消和历史回放](docs/recovery.md)。

## 比较固定规则结果

~~~sh
uv run --locked nav2-triage diagnose examples/incidents/protection.json
uv run --locked nav2-triage diagnose examples/incidents/stale.json
uv run --locked nav2-triage diagnose examples/incidents/uncertain.json
~~~

三组样例的速度曲线相同。输出指令在 2.0 秒归零，里程计在 2.1 秒开始持续报告静止。改变保护信号、扫描数据和时钟声明后，诊断结果如下。

| 合成工单 | 规则结果 | 主要依据 |
|---|---|---|
| [保护区域触发](examples/incidents/protection.diagnosis.json) | expected_stop | 监测器报告已配置的 FrontStop 区域触发，扫描数据年龄 35 ms |
| [扫描观测过期](examples/incidents/stale.diagnosis.json) | mechanism_supported | 监测器报告 invalid source，扫描数据年龄 585 ms，样例超时 500 ms |
| [时钟无法对齐](examples/incidents/uncertain.diagnosis.json) | inconclusive | 与第一组共用录制，监测器的时钟声明来自另一台主机 |

在 PowerShell 中从第二份结果回查触发停车的监测器记录。完整字段、阈值来源和适用范围见[诊断运行说明](docs/diagnosis.md)。

~~~powershell
$cli = ".\.venv\Scripts\nav2-triage.exe"
$case = "examples/incidents/stale.json"
$result = & $cli diagnose $case --json | ConvertFrom-Json
& $cli locate $case $result.observation.evidence_ids[0] --run-id $result.run_id --json
~~~

## 单独检查数据质量

~~~sh
uv run --locked nav2-triage inspect examples/stop/manifest.json
uv run --locked nav2-triage inspect examples/stop/manifest.json --json
uv run --locked nav2-triage preflight examples/stop/manifest.json
~~~

Windows 用户在环境建好后可以直接运行 `.\.venv\Scripts\nav2-triage.exe inspect examples\stop\manifest.json --json`。

[合成停车样例](examples/stop/manifest.json)包含 12 条消息。检查窗口为 [1.2 s, 1.5 s)，其中上游速度指令有 1 条，输出有 3 条。报告还会提示缺少 5 个角色。此时只能确认数据覆盖情况，无法据此确定停车原因。

在 PowerShell 中回查最后一条观测。每次预检会创建新的运行 ID。

~~~powershell
$cli = ".\.venv\Scripts\nav2-triage.exe"
$case = "examples/stop/manifest.json"
$result = & $cli preflight $case --json | ConvertFrom-Json
& $cli locate $case $result.evidence[-1].evidence_id --run-id $result.run_id --json
~~~

最后一条观测位于输出通道 2，通道内序号为 4，记录时间为 1.4 秒。线速度和角速度均为零。上游在同一时刻没有消息，工具不会填入假想速度。

查看[整包检查](docs/inspection.md)、[预检与证据回查](docs/preflight.md)以及[预期预检结果](examples/stop/preflight.json)。本项目仅接受已完成写入、来源可信的本地录制。

## 开发入口

| 要做的事 | 先读 |
|---|---|
| 了解首版采用和暂缓的技术 | [ADR 0001 · 运行时与技术边界](docs/decisions/0001-runtime.md) |
| 查看七个项目分别借鉴了什么 | [源码与文档调研](docs/research/harness.md) |
| 跟踪一次模型请求、工具调用、恢复和证据写入 | [系统架构](docs/architecture.md) |
| 了解机器人信号、判断规则与接口 | [诊断契约](docs/diagnostic-contract.md) |
| 验证 Agent 调用、预算与终止条件 | [离线调查与 Harness](docs/investigation.md) |
| 新增文件、模块或准备合并 | [贡献与仓库规范](CONTRIBUTING.md) |
| 跟踪交付进度或验收版本 | [首版开发清单](docs/delivery.md) |

## 首版怎样才算有用

同一份记录，工程师可以先离线查看信号，再让 Agent 选择需要补查的证据。换一份隐去关键数据的记录，系统应该撤回无法成立的判断。每个结论可点击定位到文件、通道和时间窗。导出的报告区分直接观测、机制解释、尚未确认的信息和下一步。

## 计划范围

- **v0.1**　离线 MCAP，单台地面移动机器人，已知部署映射，单次异常停车，CLI 与本地交互式 HTML 报告。模型可选，工作台和命令行共用调查结果格式。
- **v0.2**　浏览器工作台、只读在线采集、工单补采和版本对照。上线前验证权限、掉线和资源开销。
- **v0.3**　隔离仿真复现、修复前后对照、保护用例和 CI。只有真正重跑后才授予“已复现”状态。

- **v0.4**　源码定位、隔离补丁审核和可移交的回归用例。当前实现与待验收项见[路线图](docs/roadmap.md)。

## 许可证

项目采用 [MIT 许可证](LICENSE)。第三方依赖遵循各自的许可证。

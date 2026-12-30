# Nav2 Triage

**移动机器人导航故障调查与回归验证工作台** · ROS 2 Nav2 incident investigation and regression testing

[MIT](LICENSE) · [架构](docs/architecture.md) · [开发路线](docs/roadmap.md) · [贡献指南](CONTRIBUTING.md) · [CI 配置模板（尚未启用）](docs/ci.yml)

**开发源码 · 0.1.0.dev83**　机器人在导航中突然停车，工程师需要判断哪一段最先改变了速度指令，停车保护是否正常，以及修复会不会引入新的风险。Nav2 Triage 把 ROS 2 MCAP、监控参数、Git 源码和仿真回执放在同一张工单里。受限 Agent 提出调查步骤，宿主核对工具权限、预算和证据引用，工程师审核隔离补丁。

![过期帧回归对照。左侧比较两次采样的帧龄与停车阈值，右侧列出速度、监控动作和录制摘要](docs/engineering-regression.png)

**一个会被门禁拦下的修复**　发布节点重写时间戳后，过期帧看起来只有 285 ms，低于 500 ms 的停车阈值。仿真中机器人仍以 0.2 m/s 行驶。该版本通过 12 项检查中的 10 项，两个过期帧场景都失败了。[复核这组证据](docs/version-gate.md)

**从同一张工单核对两种解释**　[EA-019 工单演示](docs/case-rehearsal.md)将事件帧、部署读回、发布端源码和隔离回归关联。可在加入冲突读回后查看调查为何暂停，也可以将下一项核查带入人工复核。

## 直接试用

[dev78 阶段验收说明](docs/p2-acceptance.md)列出离线试用包与维护者原始资料各能复核哪些内容。源码开发环境可运行 `python -m scripts.accept_p2 --output runs/trial-p2`，打开输出目录中的 `index.html`。

[下载已发布的 dev78 试用包、校验文件和验收报告](https://github.com/shayangyang11-ux/nav2-triage/releases/tag/v0.1.0.dev78)。解压试用包后直接打开 `demo/p2/index.html` 查看阶段报告。要操作工单，按 `START-HERE.md` 安装随包提供的 wheel，再启动工作台。首次安装依赖可能需要联网。另见[源码不可用时的审核流程](docs/engineering-workbench.md)和[实验脚本的过期请求保护](docs/experiments.md#网页和脚本同时操作一个实验)。

**执行反馈与自我修正**　[配对复审](docs/costmap-feedback.md)从两份失败方案出发。四条路径都消除了对正确修复的误报，带反馈的两条路径仍漏检故障。附逐轮请求摘要和离线复核命令。

**从减速异常到回归测试**　[陌生组件触发条件调查](docs/limiter-discovery.md)用两次上游修复交叉运行原测试，验证 35,316 组输入。DeepSeek Flash 在本轮未补齐规则遗漏的条件。可离线重放模型回执并生成带单变量对照的 C++ 回归测试。

**速度指令为什么没送到**　[跨模块调查](docs/chain-inquiry.md)结合部署文件、运行时话题及消息计数，区分类型不一致、重映射错误、节点未激活与上游未发送。附 Jazzy 隔离实测资料和离线 Agent 接口。

**思考模式能改善判断吗**　[9 组配对实验](docs/chain-thinking.md)中，开启思考补对了两种输入链路故障，也有 4 例在交付前耗尽输出预算。可离线核对 18 份脱敏回执。

**实验设计对照**　[同一工单上的增强规则与两组 DeepSeek Flash 方案](docs/costmap-design.md)都可离线复查。两组模型在首次发布就检查增量，误拒了正确修复。增强规则在这一组件场景通过。

**开发源码新增**　[代价地图订阅顺序回归](docs/costmap-bench.md)保留了 40 次独立启动的逐轮观测。旧版提前订阅时 5/5 正常，迟到订阅时 5/5 缺少底图。在源码根目录执行 `python -m scripts.costmap_bench.evaluate evals/p3/k7 --verify --html k7.html`，无需 ROS 即可生成离线报告。

包内的 `demo/validation/rehearsal.json` 可以核对同一事件在两种部署声明下的调查分支。若提交声明冲突，工作台保留现场证据并阻止补丁准备。

## 从源码试用

**手上已有 ROS 2 MCAP**　运行 `nav2-triage intake robot.mcap`，先看速度指令和里程计是否录全。可复用设备配置核对话题、时钟及运动模型，确认后生成调查清单。[从单份录制进入调查](docs/intake.md)

**手上只有 ROS 2 DB3**　运行 `nav2-triage motion-review robot.db3` 查看通道。确认同车的速度指令和里程计后，可检查零速指令前后有没有对应的运动变化。[复核五份 TurtleBot3 公开录制](docs/motion-review.md)

**什么时候值得用 Agent**　[离线对照报告与复现步骤](docs/agent-value.md)分别比较代码定位和主动取证。三例历史修复中，模型与增强规则都选对两次文件，模型有两次定位到改动附近。实录缺少独立根因标签，单列证据缺口。

**复核公开故障工单**　[速度平滑器的四次历史修复](docs/upstream-tickets.md)展示了如何结合工单配置筛选实际执行的代码路径，以及为什么仅按时间戳去重可能漏掉速度变化。

**两帧时间相同，速度却变了**　[用公开仿真输出复核时间戳](docs/stamp-integrity.md)。在工作台点击前后两帧查看速度差异和证据 ID，核对录制顺序能否支持停车归因。

**追溯重复时间戳**　运行 `nav2-triage stamp-trace manifest.json`，沿实际控制链逐段核对输入输出。在[三组对照工单](docs/stamp-trace.md)中，底盘输出完全相同，上游证据却支持不同的排查方向。

**验证升级是否生效**　[复跑 Nav2 #5857](docs/smoother-bench.md)，比较修复前、修复后默认配置和显式开启参数的三份 ROS 2 录制。三组实验同时检查时间戳和速度响应。

**比较自主调查与增强规则**　[同预算复核六个情境](docs/deployment-audit.md)。增强规则与 DeepSeek Flash 各取证 15 次。在人为混入另一轮参数时，模型未识别出冲突，报告保留了错误判断及复核路径。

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

## 进一步核对

- [按场景查看功能](docs/usage.md) · 从真实公开录制预检、只读采集到补采与工单恢复。
- [模型与规则的定位对照](docs/upstream-location.md) · 仅三个 Nav2 历史案例，现有结果不足以证明模型普遍优于规则。
- [工单复跑](docs/case-rehearsal.md)与[离线验收](docs/acceptance.md) · 查看部署冲突、版本回归和故障恢复的验证范围。

项目采用 [MIT 许可证](LICENSE)。第三方依赖遵循各自的许可证。

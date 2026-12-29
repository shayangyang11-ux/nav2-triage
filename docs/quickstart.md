# Nav2 Triage · 开发预览版

优先体验本阶段功能时，解压后打开 `demo/p2/index.html`。查看[阶段验收矩阵与复跑命令](p2-acceptance.md)，核对时间戳异常、同版本配置冲突和主动取证。浏览本地报告无需 ROS、模型 Key 或网络。

只看报告时，解压后打开 `demo/index.html` 即可。要操作工单，请先按下方「从空目录重跑」安装 wheel。首次安装依赖需要联网或已有本地缓存。本次发布只提供轻量包。

包内 `demo/validation/rehearsal.json` 记录合成工单的源码候选、冲突拦截和三个版本的回归结果。它用于核对历史回执，不包含工作区数据库。重新演练见[工单说明](case-rehearsal.md)。

安装当前 wheel 并确认 Git 可用后，双击 `start-investigation.cmd`，按[工单演示](case-rehearsal.md)核对源码候选和部署冲突。

安装 wheel 后可双击 start-field-demo.cmd，查看[事件调查与现场验收复核](site-acceptance.md)。合成演练会显示待补证。
同一目录的 experiment.html 展示[扫描时效实验](experiments.md)及两条时间曲线。
安装本版 wheel 后，Windows 用户可双击 start-experiment-demo.cmd，在 A03 工单的「实验验证」中预览、批准和启动新的实验。

配置好 Ubuntu 24.04 后可使用 `start-jazzy-bench.cmd` 运行 [Jazzy 实验台](jazzy-bench.md)。

使用 `start-simulation-review.cmd` 可以[复核合成仿真录制](simulation.md)。

双击 `start-regression.cmd` 可在本机运行[扫描时效回归](regression.md)，无需启动工作台。

已安装 wheel 后，双击 `start-demo.cmd` 可打开带两次调查的独立演示工单。双击 `check-workbench.cmd` 可在临时目录复跑故障检查。详见[离线验收](acceptance.md)。构建时的检查结果位于 `demo/validation/acceptance.json`。

解压全部文件后直接打开 `demo/index.html`。选择 A01 的调查报告，确认上游指令断流、下游停车和录制丢包提示。再查看 U01，平滑通道完全缺失时应提示补采。两者均使用合成 MCAP。整个浏览过程无需联网。

在“无效观测源追查”中打开 A05，点选节点日志，核对它比停车请求早 3 ms。对照 A04 的扫描首帧与 A03 的重复时间戳。三个案例复用同一评测集中的素材，单独验证新流程。

在“部署配置对照”中先打开 N03 的区域启用与区域禁用两份报告。它们使用相同的 MCAP。查看“部署配置核查”，对比区域动作、超时来源与监测事件。再看 A03 的单源与多源条件。

在“时序变换链”中对照“双时刻插值”和“向未来外推”。先看查询标记是否位于青色采样区间内，再点击对应的变换记录。查看 [7 项核查和参考结果](transforms.md)。

在“调查决策与现场补采”中打开变换证据报告。切换到第 6 步和第 7 步，核对剩余次数和新增的反证。打开多源案例，导出现场补采单，查看 /demo/rear_points 的配置来源。详见[决策与补采说明](planning.md)。

在“运行成本与策略对照”打开“查看分步成本”。点击任一步核对候选与实际选择，导出运行明细。计时和合成数据的解释见[运行分析说明](runtime.md)。

打开工单档案 `demo/case/case.json`，对照首次调查 `demo/case/v1.html` 与补充变换证据后的 `demo/case/v2.html`。两次调查引用不同的原始清单，归入同一合成工单。包内只附导出件。重建本机工单数据库及受管目录见[工单说明](cases.md)。

在下方重跑完成后，可执行 `uv run --no-sync nav2-triage serve --db trial-case/workbench.sqlite --upgrade`。按[服务说明](service.md)提交调查、查询进度或恢复中断任务。

完成下方 wheel 安装后，可双击 Windows 启动脚本 `start-workbench.cmd`，也可执行 `uv run --no-sync nav2-triage serve --db workbench.sqlite`。打开终端给出的本机地址并输入一次性启动码。导入示例和操作步骤见[浏览器工作台](workbench.md)。

## 从空目录重跑

只需解压后的文件和 uv。首次安装 Python 3.12 和锁定依赖时可能访问软件源。无须 ROS、开发仓库或模型密钥。请在解压目录执行。

~~~sh
uv sync --locked --python 3.12 --no-dev --no-install-project
uv pip install --no-deps nav2_triage-0.1.0.dev80-py3-none-any.whl
uv pip check
uv run --no-sync python -m evals --output trial --followups
uv run --no-sync python scripts/demo_case.py --output trial-case
~~~

打开 `trial/index.html`。预期固定规则和脚本 Agent 各通过 12 项，另通过 3 项追查、5 项配置对照、7 项变换核查和 10 项决策与补采检查。NT-011-E 默认复用 10 个场景各跑 3 轮。串行和双线程工具结果应逐项一致。运行 ID 和耗时会变化。再次运行时使用新输出目录。把 `--followups` 换成 `--shifted` 可复核另一组基础案例的时间戳和话题名。

记录操作系统、uv 版本、命令退出状态、两条路径的命中数和无法复核的工单编号。反馈时请勿附带现场录制或密钥。包内 `SHA256SUMS` 可用于核对各文件是否损坏，不能验证发布者身份。README 面向源码仓库，试用包仅包含复现所需子集。

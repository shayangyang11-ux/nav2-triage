# 工程与贡献规范

**适用范围**　[质量检查工作流模板](docs/ci.yml)包含 Linux 和 Windows 的离线检查。当前仓库未启用自动运行。维护者启用时将模板移至 `.github/workflows/ci.yml` 并核对首次运行结果。真实厂商调用独立于 CI，禁止向测试或 PR 注入服务密钥。新目录随第一个实际用例创建。

在项目根目录运行本地检查。安装测试在临时目录按锁文件安装运行依赖，再安装与 pyproject.toml 版本一致的 wheel，核对依赖、示例检查结果及预检到回查的完整流程。

~~~sh
uv sync --locked --python 3.12
npm --prefix web ci --ignore-scripts
uv run --locked python scripts/export_openapi.py
npm --prefix web run typegen
npm --prefix web run build
uv run --locked ruff format --check .
uv run --locked ruff check .
uv run --locked pyright
uv run --locked lint-imports
uv run --locked pytest -q
uv run --locked python scripts/export_contracts.py --check
uv build --wheel
uv run --locked python scripts/wheel_smoke.py
uv run --locked python scripts/build_preview.py
uv run --locked python -m evals --shifted --output runs/ci
~~~

工作台构建和浏览器联调用 Node.js 24 和已安装的 Chromium 系浏览器。Windows 默认 Edge，Linux 默认 Chrome，环境变量 REPORT_BROWSER 可指定 Playwright 浏览器通道。以下依赖仅供测试。修改界面后先运行 `uv run --locked python scripts/export_contracts.py` 更新示例，再检查静态文件和交互。

~~~sh
cd tests/browser
npm ci --ignore-scripts
npm run format:check
cd ../..
uv run --locked node tests/browser/report.cjs runs/ci/index.html
uv run --locked node tests/browser/workbench.cjs
~~~

### 工作台交付

dev78 起，预览包使用已安装的 wheel 运行[阶段验收](docs/p2-acceptance.md)。构建前可在新目录执行 `python -m scripts.accept_p2 --output runs/p2-check`，再使用同一命令追加 `--verify`。仅接受合成夹具和固定摘要，禁止把本地 runs 整体加入归档。

轻量包的构建会在独立环境安装 wheel 并执行合成工单、旧库还原、进程异常退出、SSE 重连和资料损坏演练。Windows 免安装包另按[离线交付说明](docs/acceptance.md)构建。对本机构建的 ZIP 运行以下命令，可核验清单并从归档里的验收数据生成同名离线 HTML。将路径换成实际构建的文件。

~~~sh
uv run --locked python scripts/release_report.py dist/nav2-triage-0.1.0.dev79-preview.zip
~~~

复核免安装包时可从解压目录运行仓库里的 tests/browser/workbench.cjs。将 WORKBENCH_PYTHON 指向解压目录下 runtime/python.exe 的绝对路径。测试只允许页面请求该次启动的本机服务。测试输出为合成工作区与截图，不要提交数据库或用户资料。

## 1　仓库布局

采用一个仓库、一个 Python 发布包、明确的组合入口。首版就按业务责任隔离，避免为每个模块建立独立服务。以下是目标文件归属，后续组件按里程碑引入。

~~~text
nav2-triage/
├── README.md                       产品边界、安装与可验证示例
├── CONTRIBUTING.md                 开发、测试与合并约定
├── pyproject.toml / uv.lock        依赖、工具配置和锁文件
├── src/nav2_triage/
│   ├── domain/                     不依赖 I/O 的工单规则和数据类型
│   │   ├── incident.py
│   │   ├── evidence.py
│   │   └── verdict.py
│   ├── diagnostics/                可直接测试的领域计算
│   │   ├── baseline.py             D01 规则裁决、补采建议与结论边界
│   │   ├── mapping.py              角色匹配与冲突检测
│   │   ├── timebase.py
│   │   ├── velocity_chain.py
│   │   ├── observation.py
│   │   └── navigation.py
│   ├── harness/                    不含 ROS 业务的受限执行循环
│   │   ├── protocol.py             模型、动作、工具结果与校验协议
│   │   ├── budget.py               尝试前预留、用量结算、墙钟与次数上限
│   │   ├── loop.py                 步骤推进、预算与终止
│   │   ├── context.py              证据选择、裁剪与调用配对
│   │   ├── policy.py               作用域、权限与参数约束
│   │   ├── executor.py             调度、取消与回执
│   │   └── events.py               版本化执行事件
│   ├── application/                用例层，连接调查和检查器
│   │   ├── inspect.py              清单加载、本地文件边界与检查编排
│   │   ├── preflight.py            预检、证据标识与复核
│   │   ├── diagnose.py             离线单工单诊断入口
│   │   ├── ports.py                RecordingReader、IncidentStore 等接口
│   │   ├── investigate.py          建立调查，控制状态迁移
│   │   ├── history.py              恢复原调查、检查回放策略
│   │   ├── report.py               组合录制快照、调查与规则判据，验证引用
│   │   ├── cloud.py                外发清单、预算和授权核对
│   │   ├── comparison.py           同条件云端结果对照
│   │   ├── storage.py              存储契约和版本化检查点
│   │   ├── tools.py                领域工具声明与处理器装配
│   │   └── verify.py               发布前核对证据和判据
│   ├── adapters/                   外部协议和副作用只在此实现
│   │   ├── recording/mcap.py
│   │   ├── recording/scan.py       记录扫描、校验与文件摘要
│   │   ├── recording/samples.py    有界窗口、消息头与平面速度解码
│   │   ├── models/scripted.py      离线模型，只读取本步上下文
│   │   ├── models/disclosure.py    允许字段、动作协议和回执编号
│   │   ├── models/cloud.py         固定 HTTPS 目的地、响应解析与用量估价
│   │   └── storage/                SQLite 事务、版本检查、证据索引
│   ├── interfaces/cli.py           命令注册、统一错误处理和退出码
│   ├── interfaces/commands/        采集、设备、诊断、调查、云端和运行记录命令
│   ├── interfaces/report/          离线 HTML、SVG 轨道、判断依据与证据视图
│   ├── resources/                  随包分发的手册、模板和工具描述
│   └── bootstrap.py                唯一的依赖组合入口
├── contracts/                      对外清单、报告、事件的版本化 Schema
├── tests/                          单元、契约、集成、架构与端到端
├── evals/                          模型任务、评分规则和独立标签
├── examples/                       授权可公开的录制、清单与预期结果
├── docs/                           决策、架构、契约、运行说明
└── docs/ci.yml                     离线检查模板，普通 PR 无需模型密钥
~~~

React 工作台位于 `web/src`，HTTP 入口在 `src/nav2_triage/interfaces/http`。工作台编排位于 `application/workbench`，实验判据和回归目录位于 `application/experiments`。实验模块通过协议接收资料，不能反向依赖工作台。设备侧与主程序通过版本化契约通信。原始客户数据、缓存、数据库、密钥、运行日志和临时试验不得提交。

## 2　允许的依赖

表中箭头表示“左侧允许导入右侧”。默认禁止未列出的跨包依赖；同包内部禁止循环。外部库限制另行检查。

| 包 | 可以直接导入的内部包 |
|---|---|
| domain | 无 |
| diagnostics | domain |
| harness | 无，通过 protocol 定义自身需要的抽象 |
| application | domain、diagnostics、harness |
| adapters | application 的公开契约、domain、harness 的公开协议 |
| interfaces | application 的公开入口和结果类型 |
| bootstrap | 全部，用于构造对象和注入依赖 |

- 组合入口实例化 Reader、Store、模型、工具和服务，再把服务传给 CLI。CLI 不反向导入 bootstrap。禁止使用全局单例绕过组合入口。
- domain 不接触文件系统、网络、数据库、模型 SDK、ROS、Web 和 CLI。diagnostics 接收已规范化的信号，禁止直接读取 MCAP。harness 不导入 Nav2 类型或厂商 SDK。
- 每个包声明公开 API。跨包禁止访问其他包的私有文件。适配器之间通过应用服务组合。新增供应商只添加相应适配器、注册和契约测试。
- 开发时使用 [Import Linter](https://import-linter.readthedocs.io/en/stable/contract_types/) 的分层、独立与禁止依赖约束；补充架构测试检查直接导入白名单、循环与具体 SDK 归属。加入一个故意违反规则的负例，证明检查会失败。

## 3　文件与接口纪律

修改存储实现时核对[事务与恢复约定](docs/decisions/0002-checkpoints.md)。持久化测试使用独立临时数据库。进程中断测试只结束专用测试子进程。不得在用户的调查库上执行故障注入或迁移试验。

维护 Harness 时，先核对[动作契约](contracts/v1/action.schema.json)和[运行边界](docs/investigation.md)。模型适配器只能从 harness.protocol 引入运行时类型。新增工具需要同时提交权限与前置条件、输入作用域、输出投影、证据回查和负例测试。任何扩展都要保留独立运行 diagnose 的能力。

- 一个文件围绕一种变化原因。判据变更、厂商格式变更、数据库迁移和页面展现应能分别评审。避免用 utils.py、common.py 或单个 agent.py 收纳无关逻辑。按职责拆分，不按任意行数拆文件。
- 公开 API 使用类型、明确单位与失败语义。协议在使用方定义，边界数据严格校验。时间字段带时钟域和单位。禁止跨层传供应商消息对象或动态字典充当完整业务状态。
- 接口只有一个权威来源。版本化外部模型导出 JSON Schema 并在 CI 校验漂移；兼容扩展追加字段，破坏性变更升主版本、提供迁移样例，保留上一个公开版本的读取测试。
- 提示、Skill、工具描述、参数默认值和诊断阈值均有版本。新增工具同时声明输入输出、权限、最大返回量、取消、超时、恢复策略和失败分类。不得执行未经审核的脚本插件。
- 错误保留原因、输入标识和可操作提示。日志使用工单、运行、步骤和调用 ID 串联。不得吞异常、记录密钥或在模型错误时伪造正常结果。

## 4　测试与合并

| 位置 | 必须验证的行为 |
|---|---|
| tests/unit | 领域阈值边界、时钟跳变、未知值与零值、预算终止 |
| tests/contract | 每个模型和工具适配器同一组契约，覆盖分片、非法参数、超时、取消 |
| tests/integration | 真实格式小 MCAP → SQLite → 证据反查；中断恢复与迁移 |
| tests/architecture | 禁止依赖和循环，领域包在无 ROS、无模型 SDK 环境可导入 |
| tests/e2e | 在干净环境安装构建的 wheel，用 CLI 生成报告并复核；后续加浏览器测试 |
| evals | 隔离模型评分；昂贵或非确定性的试验与离线测试分别运行 |

每个 PR 聚焦一个可复核行为，附需求编号、影响范围、失败样例、测试记录和回退方式。修复缺陷先补失败测试。新增依赖说明替代方案、许可和包体影响。更改依赖方向、权限或存储语义需新增 ADR。

**合并检查**　锁定安装 → Ruff 格式与静态检查 → Pyright 严格类型检查 → 架构约束 → pytest → wheel 安装与 CLI 冒烟 → 契约和文档链接检查。Linux 为主，离线路径覆盖 Windows。ROS 与模型联网测试单独触发，不向外部贡献的 PR 提供密钥。

**发布检查**　标明支持矩阵、版本差异、已知限制、示例来源、脱敏和再分发权限，确认项目许可证后才对外发布。每个对外声称的能力都有可重跑命令和产物。没有实机数据时标明仿真验证，没有真实模型测试时不得将脚本结果称为模型表现。

# NT-013-E · 采集证据包导入与补采复核

面向拿到 [collector-export 证据包](bundles.md)的调查人员。可使用合成回放、ROS 2 现场录制和中断恢复副本。整个导入流程在工作站完成，无需连接机器人。当前诊断范围为 D01 单控制链停车调查，按设备配置选择控制链和运动模型。

## 从一个 ZIP 开始

按[合成案例](bundles.md#用合成案例复现)生成 `runs/window.zip`，然后用源码版启动工作台。

~~~sh
uv run --locked nav2-triage serve --db runs/workbench.sqlite
~~~

1. 在[本地工作台](workbench.md)选择「新建工单 → 采集证据包」，直接选择 ZIP。包内缺少设备配置时，另选编制任务时的原始 `target.json`。包内已有配置时禁止覆盖。收到独立传递的整包摘要时，填入 64 位小写 SHA-256。摘要只能核对副本，无法认证发送人。
2. 点击「上传并预检」。核对设备、采集模式、任务、录制状态、消息数和质量提示。窗口演示应显示离线回放、46 条消息和 `/demo/scan` 消息头时间戳重复。录制完成只说明采集流程结束。预检覆盖、调查结论和质量提示分别判断。
3. 确认建单后点击「开始调查」。短窗口演示的结果为证据不足，原因是无法确认运动到静止的变化。时间轴保留 46 条消息，可定位底盘输出和里程计。重复时间戳本身不证明停车根因。
4. 「人工复核」中选择「接受边界并申请补采」，核实话题和理由后提交。选择「下载补采单」保存已批准的 JSON。下载仅生成文件。编制新任务仍须通过[现场策略与设备配置](collector.md)。例如将下载文件命名为 `plan.json` 后，在此合成案例中执行以下命令。

~~~sh
uv run --locked nav2-triage collector-prepare examples/collector/request.json examples/collector/target.json --policy examples/collector/policy.json --plan plan.json -o runs/follow-up.json --json
~~~

5. 收到按这份任务生成的补采 ZIP 后，在原工单选择「登记补采资料 → 采集证据包」。核对原调查、计划摘要和通道，逐项填写依据，确认追加。选择「已覆盖」时必须有匹配记录。新的实车试验应选择「另一次复现实验」，逐项记为无法比较。不同设备只能登记为独立复现。绑定补采计划的 ZIP 不能独立建单。原计划已被替换、话题不匹配或原调查不符时拒绝追加。
6. 在新版本运行调查，回查旧版本或进入「版本对照」。每个资料版本只分析自己的录制，不拼接不同实验的时间轴。

## 命令行和 API

~~~sh
uv run --locked nav2-triage case create runs/window.zip --title "回放窗口复核" --db runs/cases.sqlite --json
uv run --locked nav2-triage case verify <case-id> --db runs/cases.sqlite
uv run --locked nav2-triage case export <case-id> --revision 1 --db runs/cases.sqlite -o runs/exported
~~~

- `case create` 和 `case append` 支持 ZIP、可选的 `--sha256` 和缺失配置时的 `--target`。工单追加沿用版本检查，绑定补采时还需 `--source-run-id` 和 `--handoff`。交接 JSON 使用 [Handoff](../contracts/v1/revision.schema.json)，含登记人 actor、原复核版本 review_version 和按从零开始的项号填写的 items。初次通过服务打开旧版 CLI 库请参阅[升级说明](service.md)。
- `POST /api/v1/imports` 使用 multipart 字段 bundle、可选文件 target 和可选文本 sha256，与 manifest、recording、parameters 两种提交方式互斥。沿用本机会话、CSRF、总请求上限 1 GiB、单个待确认预检及 15 分钟有效期。确认时重新核对资料标识。未确认的上传不会建单。确认不会启动调查。
- `case export` 保留原始 `capture.zip`、派生的 `manifest.json` 和 `recording.mcap`，单独提交的配置一并保留。跨工作站交付时使用原包和必要的外部配置。单独重导清单会按普通事件处理，缺少采集来源。工单关联的 `case report` HTML 和内嵌 JSON 保留来源和采集提示。

## 证据边界

以下为整包默认行为。如需定位长录制中的某次停车，可在确认前[设置事件窗口和独立运动记录](field-review.md)，提供当时的目标、观测源超时与时钟依据。

- 验包检查成员、任务、质量或恢复回执及 MCAP。只将已核验的录制流写到固定文件名。原包和工作副本通常占两份录制空间，上传与预检还需要临时空间。原包、导出目录、报告和补采单可能包含敏感信息，按现场要求保管。
- 使用全部消息的最小录制时间至最大时间加 1 纳秒的半开窗口。现场采集器按系统时钟记时，合成回放使用仿真时钟。不会推断消息头与录制时钟同步，也不填造目标、节点阈值、参数或 TF 查询。未进入本次诊断的通道仍留在原包内，以 `context_only` 标注。
- 恢复文件始终标为部分证据。缺少绑定的质量报告时无法还原该次采集的完整质量指标。缺少运动证据时可依据已核验的控制链生成补采建议。历史时间仅供参考，计划不具有车端执行权限。

# NT-013-G · 现场验收复核

验收单位为同一设备、同一软件版本和同一设备配置下的一组工单。程序重新校验托管资料、回放原有调查，再对照验收清单。不会执行新的模型调用、联系机器人或改写工单。请在工作区空闲时执行，核验期间持有工作区写锁，其他写操作可能返回 busy。

## 运行合成演练

Windows 用户可双击 start-field-demo.cmd，或在已安装环境中执行以下命令。输出目录必须是新目录。免安装包将 python 替换为 runtime\python.exe。

~~~sh
python -I -B -X utf8 scripts/accept_capture.py --output runs/site-demo
~~~

打开 incident.html 查看停车证据，再看 site-review.html。演练使用内置合成 ZIP 和事件单。78 条消息中，里程计在 2100 ms 记录停车。程序核对证据 ID、诊断边界、原包导出和事件单回读。演练成功时，现场复核必须显示待补证，实车符合条件数为 0。脚本同时写入 workbench.sqlite 及其托管资料、site-plan.json 和 site-review.json。重复检查可用以下命令，报告路径应为新文件。

~~~sh
nav2-triage case acceptance runs/site-demo/site-plan.json --db runs/site-demo/workbench.sqlite -o runs/site-demo/recheck.html --json
~~~

免安装包的命令行入口为 `runtime\python.exe -I -B -X utf8 -c "from nav2_triage.bootstrap import main; raise SystemExit(main())"`，后面接 case acceptance 及上述参数。演示场景应返回 1。

## 准备真实工单

按[事件复核](field-review.md)导入授权现场的原始包。在查看诊断结果前，依据独立记录确定测试场景和判定依据。在事件单中填写软件版本、独立参考来源、编号和观察到的运动。每次试验使用独立工单。完成调查后回查证据，由现场人员复核和结案。未解决的异议保留在工单中，勿为通过检查而结案。

本版采用以下四类场景作为内部试点的最低覆盖，尚不能据此估算准确率。使用既有异常工单和经批准的记录，不要求在运动中制造故障。

| scenario | 应有证据 | 符合条件的结论 |
|---|---|---|
| continuous_motion | 连续行驶，独立记录与实测里程计一致 | no_stop_observed |
| expected_stop | 预期停车，具备目标结束或已验证的保护依据 | expected_stop |
| unexpected_stop | 异常停车，另有依据标明控制链边界 | boundary_localized 或 mechanism_supported，且边界匹配 |
| insufficient | 已知缺失的记录和独立参考 | inconclusive，原因符合预期，给出下一步检查或补采单 |

前三类需完整采集和一致的运动对照。证据缺失类允许部分录制、恢复记录和无法判断的运动，仍拒绝独立记录冲突。所有场景都排除离线回放、合成标注、缺少独立记录、未结案、旧版本与非最新调查。重复的 MCAP 摘要或参考编号会同时阻断涉及的各行。同一录制切多个窗口不能增加独立样本数。其他通道的采集提示仍须人工核查。

## 冻结与核对清单

以演练输出 site-plan.json 为结构示例，填写[现场清单契约](../contracts/v1/site-plan.schema.json)。最多 64 项、64 KiB。对外转交前核对设备别名、参考编号和现场资料的保密要求。

- device_id 和 software_version 分别对应原始设备配置与事件单。target_sha256 取 task.json 中同名的规范化设备配置摘要。
- physical_session 填真实场次记录编号，read_only_audit 填采集身份及只读权限核查记录编号。保留原始图检查、设备身份、时钟与 DDS 权限记录。程序只检查编号存在，不能验证外部凭据、独立性或现场真实性。
- 每个 trial 填写 case_id、version、run_id、scenario 和 expected_reason。通过 case show 的 JSON 获取当前工单版本和最新调查编号。version 是工单变更版本，不是资料序号。预期原因使用 D01 原因代码。仅异常停车须填 expected_boundary，如 smoothed_to_output。预期原因与边界应来自独立复核标准，不能照抄待测报告。
- 计划摘要按规范化内容计算。保存原始计划、对应的数据库与 .assets、输出 JSON 和 HTML。更新了工单应另存计划再复核，旧的结果仅描述当时的快照。

[结果契约](../contracts/v1/site-review.schema.json)记录逐案阻断项、场景缺口、实际判定及追溯标识。eligible 统计逐案符合条件的数量，全局场次凭据或场景仍可能缺失。任何提交项不合格都不能进入待签核状态。

| 退出码 | 含义 |
|---|---|
| 0 | ready_for_signoff，资料具备现场签核条件，仍需人工确认 |
| 1 | blocked，检查 blockers、missing 和各行 blockers |
| 2 | 清单、参数、输出路径或工作区输入错误 |
| 3 | 无法完成本地处理，例如写锁繁忙或文件访问失败 |

签核还需独立确认设备与部署身份、只读权限、时钟同步、里程计来源、D01 阈值适用性和异常解释。摘要不能认证采集者。此工具不评定设备安全性。

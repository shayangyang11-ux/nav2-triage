# NT-017-C · 工单内的修复审核与回归对照

## 先看离线演示

已安装源码环境、构建前端且有本地 Git 的 Windows 用户可双击仓库根目录的 `start-engineering.cmd`。首次启动会在 `runs/engineering-demo` 新建独立 Git 样例和工单，重新解析三份合成版的录制、轨迹与回执。后续启动保留该目录中的工单及审核记录。打开终端显示的本机地址，输入一次性启动码。无需 ROS、联网或模型密钥。

1. 打开 AMR-01 工单，切到「修复与回归」，点「生成隔离补丁」。重复打开同一调查沿用已有工作区。
2. 点击「扫描帧」或「监控事件」回到本次调查的时间轴。核对 585 ms 的帧龄、500 ms 的超时阈值和第 17 行的首帧覆盖逻辑。
3. 展开「查看补丁差异与审核记录」。演示工单不提供现场时钟确认，无法批准试验。拒绝操作会在演示目录保留决定。
4. 切换三个候选版本。选择 retime_v2 并勾选「只看未通过」，核对两个过期帧场景。事件锚点首次采样的帧龄从 585 ms 变成 285 ms，监控输出从 0 变为 0.2 m/s。
5. 在 freeze_v2 选择「障碍物保护」。速度为零，监控却报告数据无效，未满足障碍物停车断言。可复制用例、录制和回执摘要，或展开与历史修复版的差异。

若目录创建中断，先保留原件，使用以下命令和一个全新的输出目录。启动后按 Ctrl+C 停止服务。

```powershell
python -m scripts.engineering_catalog --demo --output runs/engineering-new
$env:NAV2_TRIAGE_ENGINEERING = (Resolve-Path runs/engineering-new/project.json).Path
nav2-triage serve --db runs/engineering-new/desk.sqlite --port 8766
```

## 接入本地 Git 工程

由工作站操作者创建受信任的 [project.json](../contracts/v1/engineering-project.schema.json)。相对仓库路径从配置所在目录解析。建议将 revision 固定到完整提交 ID。工作台只读取已登记的启动入口与源码文件，浏览器无法提交仓库路径、程序或 ROS 参数。

```json
{
  "repository": "../robot-project",
  "revision": "publisher",
  "launch": "launch/monitor.launch.xml",
  "sources": ["src/scan_bridge.py"]
}
```

将环境变量指向此配置并启动已有工单库。未配置时服务保持默认调查功能。只有最新资料的最新已完成调查可写，历史调查可查看。工单需要有受支持的监控参数绑定和事件证据。[发布节点规划](repair-plan.md)只支持当前已实现的静态分析范围。证据不足时不会生成补丁。

**审核与撤回。** 工程师核对提交、部署、订阅来源和采集时钟后，方可批准隔离试验。审批检查当前工单版本、审核状态摘要、预览 ID 及原提交重新生成的字节。拒绝或撤回会选择基线副本。审批记录和工单结案意见分别保存。审核人 ID 为本地声明。单机操作前信任本地目录与配置，不要打开来源不明的配置包。

**源码不可用时如何处理**

| 工作台状态 | 可以做什么 | 恢复方法 |
|---|---|---|
| Git 未安装、仓库未挂载或提交暂不可读 | 已有补丁和工单证据通过校验后可查看。仍可拒绝待审补丁或撤回原批准。暂不展示回归结果，不能生成或批准补丁 | 恢复服务进程的 Git 环境和登记仓库，点击「刷新」 |
| 登记的分支已指向不同提交，或源码选择发生变化 | 原补丁保留为历史记录，禁止新批准，隔离回归结果 | 核对实际部署后发起新调查 |
| 工单、归档补丁或审核记录损坏 | 校验失败，停止审核。Git 不可用也不能绕过该检查 | 保留原件，用可信备份核对和恢复 |

以上操作只适用于当前可写调查。旧调查仍只读。刷新时若核验状态变化，未提交的批准表单会清空。暂时无法读取 Git 不会自动撤销已经登记的批准。

**证据关联。** 工作区在数据库同级的 `<数据库文件名>.engineering/<调查运行ID>/`。备份时连同调查库、托管资料和原仓库一起保存。审核 ID 可在补丁面板复制。审核后使用同一个工作区和审核 ID 在隔离工作站依次执行[补丁回归](patch-regression.md)、[提取回归用例](regression-case.md)、[版本门禁](version-gate.md)。门禁返回 1 的行为回归也可以登记。未完成或证据错误的运行不能登记。

```powershell
python -m scripts.engineering_catalog --workspace $workspace --repository $repository --expected $reviewId --source $caseFolder --recorded relay_v2 $relayFolder --recorded retime_v2 $retimeFolder --output runs/engineering-review
$env:NAV2_TRIAGE_ENGINEERING = (Resolve-Path runs/engineering-review/project.json).Path
nav2-triage serve --db $originalDatabase
```

若版本门禁另行绑定了 Git 对象，还要重复提供 `--git-source 候选名 仓库 提交 相对文件路径`。导出器会按预登记源码、用例和实际录制重算每份门禁，写出 [catalog.json](../contracts/v1/engineering-catalog.schema.json) 及绑定摘要的工程配置。服务启动时加载这一份快照。更换版本组时创建新目录并重启。浏览器不会启动 Gazebo，也不从报告路径读取任意文件。

工作台对照源文件、事件时序、审核记录、固定提交和证据 ID。撤回审批后刷新面板，原审批的门禁结果会停用。演示版仅展示独立合成证据。文件摘要防止误配，不能提供签名或操作者身份认证。当前适用范围限于激光扫描首帧时间戳问题与预登记发布节点，不授权合并或部署。

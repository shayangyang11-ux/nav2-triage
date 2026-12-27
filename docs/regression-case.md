# NT-017-A · 将已复现的故障保存为回归用例

首个用例覆盖 ROS 2 扫描发布节点重复使用首帧时间的故障。原版必须在持续收到旧时间戳时停车。候选必须对同一组输入恢复通行，同时保留断流、真正过期的消息和障碍物停车保护。两种时序各有六项检查，每项核对两个采样点。

## 快速复核

从项目根目录执行。仓库附带[合成示例](../examples/regression/bridge/case.json)及来自隔离 ROS 2 仿真的 12 份 MCAP。离线操作使用项目现有 Python 依赖。每次指定新的输出目录。

```powershell
python -m scripts.regression_case verify examples/regression/bridge --demo --output runs/bridge-ci
```

打开 `runs/bridge-ci/index.html`。此命令重读历史录制、速度、运动记录、保护参数和源码摘要，无需 ROS。Windows 和 Linux 的 CI 工作流已加入相同检查，结果随 timing-regression 归档。

## 生成与交接

```powershell
python -m scripts.regression_case draft runs/bridge-demo --demo --output runs/my-case
```

输入为[发布节点回归](patch-regression.md)的完整输出目录。也可以用 `examples/regression/bridge/origin` 复现生成过程。生成器先重算原试验结果。只有原版复现、候选恢复和四类对照在两种时序下全部成立，才能生成草案。随后复核复制后的证据。

交接时保留以下两部分及对应版本的项目代码。

- [case.json](../contracts/v1/regression-case.schema.json) 保存试验身份、时间锚点、超时、12 条断言、来源回执和环境摘要。用例 ID 来自规范化试验和断言，不包含本轮录制。断言由工作站从试验计划计算，包含输入摘要、检查时刻、帧龄、停车原因及指令速度。
- `origin/` 保存限定的试验输入、差异、回执、环境、退出状态、运动记录和 MCAP。无需复制原始工作路径、日志及 HTML。分享前检查源码差异、录制和环境记录。工作区用例还包含审核、提交和证据标识。

工作区模式需要将上述命令的 `--demo` 换成 `--workspace 审核目录 --repository 原工程目录 --expected 完整审核ID`。接收方需要对应的有效本地审核记录和固定提交。撤回、替换候选或缺少授权时停止核对。示例模式不能代替授权。用例不包含可执行指令，运行器只加载内置受信任源码对，不加载用户提交的模块。

## 实跑与复核新录制

```powershell
python -m scripts.regression_case run examples/regression/bridge --demo --output runs/bridge-new
python -m scripts.regression_case verify examples/regression/bridge --demo --recorded runs/bridge-new/run --output runs/bridge-recheck
```

第一条命令先重验用例来源，再通过 [Jazzy 实验台](jazzy-bench.md) 运行 12 组新试验。第二条命令重新检查新录制，支持将仿真和验收放在不同机器上。实跑需 Ubuntu 24.04、ROS 2 Jazzy、Nav2 和 Gazebo Harmonic。工作区模式在试验结束时再次检查当前审核状态。

| 报告模式 | 含义 |
| --- | --- |
| `source_review` | 生成草案或重新核对随用例交接的原证据 |
| `fresh_run` | 重新执行隔离仿真，原始输出保存在 `run/` |
| `recording_review` | 复核显式提供的录制，未启动新仿真 |

[case-result.json](../contracts/v1/case-result.schema.json) 保存来源与本次回执、逐项状态和录制摘要。JUnit 分别用 failure、skipped 和 error 表示行为回归、未复现和执行或证据错误。CI 应按进程退出码阻断。0 表示通过，1 表示行为回归，2 表示输入或证据未通过检查，3 表示执行或文件错误，4 表示未复现。缺少完整结果时不要将已生成的部分文件作为通过依据。

本命令固定源码对、试验计划和保护要求。后续发布节点可使用 [NT-017-B 跨版本回归门禁](version-gate.md) 与该用例对照。合成扫描及单刚体位移不能证明实车安全。

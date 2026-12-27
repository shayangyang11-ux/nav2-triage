# NT-016-C · 隔离补丁与人工审核

从[源码复核计划](repair-plan.md)生成一个离线试验候选。当前仅支持一类 Python ROS 2 发布问题。订阅回调把第一帧的时间保存在成员中，之后每帧都用该值覆盖自己的时间戳。唯一允许的变更是删除这条覆盖语句。仍然保留首次缓存、发布调用和保护参数。

## 在合成项目中查看差异

使用已安装的 CLI 和本地 Git。在仓库根目录运行，选择两个尚不存在的目录。示例没有实际部署和时钟证明，默认保留基线。

```powershell
python scripts/make_project_example.py runs/patch-project
nav2-triage launch-trace examples/configuration/single.json runs/patch-project --revision publisher --launch launch/monitor.launch.xml --plan-source src/scan_bridge.py --patch-workspace runs/patch-preview
nav2-triage patch-review runs/patch-preview --json
```

第二条命令返回 1 表示需要复核。工作区自带 `review.html`，不再传 `--html`。若上游建议要求补采、复核保护或没有明确位置，命令仍输出原规划，跳过目录创建。源码只符合定位条件、未通过修改前提时返回 2。工具执行失败返回 3。

| 文件 | 用途 |
| --- | --- |
| `review.html` | 静态生成快照，显示删除行、事件、影响范围、审核 ID 以及待核实项 |
| `preview.json` | [完整预览契约](../contracts/v1/repair-patch.schema.json)，包含原始计划、固定提交、证据、候选与差异摘要 |
| `baseline.py` | 从 Git 对象读取的原始文件 |
| `candidate.py` | 仅移除目标行的候选文件 |
| `change.patch` | 对原仓库路径生成的统一差异，可供工程师审阅 |

`patch-review` 默认只读。使用 [状态契约](../contracts/v1/patch-status.schema.json) 的 `active_file` 查找当前副本。每次预览绑定本次运行记录，重新生成时需要重新核对审核 ID。

## 审核与撤回

先核对原始事件、实际部署、订阅来源、逐帧采集时钟和差异。不能用回放推算值证明当前帧的原始采集时间。证据不足时保持待审，或拒绝该候选。以下命令中的审核 ID 来自本次报告，审核人使用本地标识。

```powershell
$id = Read-Host "输入已复核的完整审核 ID"
nav2-triage patch-review runs/patch-preview --decision reject --reviewer engineer01 --expected $id
```

对于另一份尚未决定、已核实采集时钟的预览，可批准隔离试验。批准时会重新从原提交生成候选并逐字节比对。只有已批准的候选可以撤回，撤回不依赖原仓库在线。

```powershell
$id = Read-Host "输入已核实采集时钟的预览 ID"
nav2-triage patch-review runs/patch-preview --decision approve --reviewer engineer01 --expected $id --repository runs/patch-project --confirm-acquisition-clock
nav2-triage patch-review runs/patch-preview --decision withdraw --reviewer engineer01 --expected $id
nav2-triage patch-review runs/patch-preview
```

| 状态 | 选用副本 | 允许后续操作 |
| --- | --- | --- |
| 待审 | `baseline.py` | 批准或拒绝 |
| 批准 | `decision/active.py` 与候选一致 | 撤回 |
| 拒绝 | `decision/active.py` 与基线一致 | 结束 |
| 撤回 | `withdrawal/active.py` 与基线一致 | 结束 |

每个决定在独占目录中写入新副本，最后写入 `record.json`。重复操作不会覆盖已有决定。若写入中断、目录不完整或内容摘要变化，停止使用该工作区并从原始输入重新生成。撤回只切换当前隔离副本，历史文件继续留存。

## 工程边界

- 使用可信的本地 Git 项目和当前用户独占的工作区。目录必须位于被查项目以外，父目录已存在。审核标识为本地声明，无法认证人员身份或防止有写权限的人重建整套记录。不要把外部预览包当作运行授权。分享前检查源码及工单内容。
- 重新检查固定提交的启动文件、参数文件及全部选定源码摘要。要求直接订阅 LaserScan、明确的空值初始化和首次缓存、相邻的覆盖和发布语句。动态绑定、附加回调逻辑、需转义的 Git 路径和带行尾注释的目标行等情况会阻止生成。
- 原文件与候选文件按字节保留换行。验证 Git 差异时对临时副本使用 `git -c core.autocrlf=false apply --check`，避免本地换行策略影响核对。没有修改全局 Git 配置。
- 审核不执行工程代码，不改变源仓库、在线参数或设备。批准后可单独发起[发布节点回归](patch-regression.md)，验证原版停车、同输入恢复、正常、断流、过期帧和障碍物。批准隔离副本不授权投产。

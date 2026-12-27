# NT-016-D · 扫描发布节点隔离回归

全部试验通过后，可将完整输出目录[生成可移交的回归用例草案](regression-case.md)。

检查一次首帧时间戳覆盖修复能否恢复通行，同时保留过期数据和障碍物停车保护。使用 [NT-014 实验台](jazzy-bench.md) 的网络隔离、时钟、MCAP 解码与刚体位移核对。此处运行的是 ROS 2 发布节点，使用真实 LaserScan 消息。先前按批次缓存的模拟适配器仍使用原入口。

## 独立合成示例

在项目根目录运行。实跑使用已配置的 Ubuntu 24.04、ROS 2 Jazzy、Nav2 Collision Monitor 和 Gazebo Harmonic。Windows 通过 WSL 的 Ubuntu-24.04 调用。资格检查和离线复核只需工作站环境。

```powershell
python -m scripts.run_patch_regression --demo --check
python -m scripts.run_patch_regression --demo --output runs/bridge-demo
python -m scripts.run_patch_regression --demo --verify runs/bridge-demo
```

每次实跑指定一个新目录。打开 `index.html` 查看两张六组对照表。示例只使用内置源码和固定数字，结果标为 `fixture_only`，不会读取或批准工作区。

## 已审核的工作区

先完成[隔离补丁审核](repair-patch.md)。使用原仓库、当前工作区和已经核对的完整审核 ID。批准前、拒绝后、撤回后和候选被修改时均无法通过资格检查。

```powershell
$id = Read-Host "输入已批准的完整审核 ID"
$target = @("--workspace", "runs/patch-preview", "--repository", "runs/patch-project", "--expected", $id)
python -m scripts.run_patch_regression @target --check
python -m scripts.run_patch_regression @target --output runs/bridge-approved
python -m scripts.run_patch_regression @target --verify runs/bridge-approved
```

工作站在启动前和出具结果前核对审核记录、当前副本、Git 提交、配置、原始文件和重新生成的差异。复核已完成的结果时也检查当前授权。撤回不会删除历史文件，执行中的隔离进程可能继续完成采集。审核记录是本地声明，无法认证操作者身份。

只有与 `laser_scan_first_frame_v1` 的原版和候选逐字节一致的源码对可进入实验。工作区模式标为 `approved_patch`。实验进程只接收数值、版本选择和障碍物开关，监督程序从受信任的仓库示例准备经摘要核对的两份源码。不会从待查项目加载模块、构建脚本或任意插件。其他源码对需要单独适配和验证。现有命名空间仍可访问用户挂载，不能作为任意代码沙箱。

## 输入与判据

- 事件组保留重复段起点、最近三帧中不重复的到达锚点、事件处扫描年龄和源超时。以首次传输延迟推算逐帧采集时间。使用相对时刻平移到仿真时钟。仅接受整毫秒到达偏移、100 至 4000 ms 超时、最多 6000 ms 扫描年龄，两个检查点都须能区分过期与恢复。
- 第二组使用相同超时，构造非均匀到达、首次延迟 5 ms、首个检查点超过超时 35 ms 的输入。两组检查点间隔分别为 10 和 20 ms。每次实跑包含 12 次独立启动。
- 每组前两次试验的原始消息时序、内容和速度请求完全相同。通过 ROS 2 向发布节点输入原始扫描，收到节点输出后按线格式精度核对除时间戳以外的字段，再传给监测器。后四次只运行候选。保护参数和前向速度请求保持一致。

| 试验 | 两个检查点的预期结果 |
| --- | --- |
| 原版复现 | 持续接收消息，但帧头过期，报告 invalid source 且停车 |
| 候选恢复 | 扫描恢复有效，输出 0.2 m/s |
| 正常供数 | 保持 0.2 m/s |
| 断流 | 首帧之后无扫描，超时停车 |
| 过期帧 | 持续输入真正的旧数据，仍然停车 |
| 障碍物 | 有效扫描在 Guard 范围内出现障碍物，触发保护停车 |

## 输出与复核

`trial.json` 保存[试验身份](../contracts/v1/patch-trial.schema.json)，`stimuli.json` 和 `plan.json` 保存输入及预期。每次试验的退出状态、日志、MCAP 与运动记录位于 `captures/`。复核重建计划，核对执行器、源码对、同输入摘要和参数，重读 MCAP，再按输出速度复算 Gazebo 位移。最终的[回归记录](../contracts/v1/patch-regression.schema.json)保存在 `regression.json`。录制、运动记录或回执缺失时不能判为通过。

| 退出码 | 含义 |
| --- | --- |
| 0 | 实验通过或离线复核通过。单独使用 `--check` 只确认资格，显示 `not_run` |
| 1 | 观察到回归失败 |
| 2 | 缺少授权、未运行、输入不支持或离线证据不一致 |
| 3 | 执行、采集或生成回执失败，检查 `failure.json` 和日志 |
| 4 | 原停车未复现或缺少判定所需的观测 |

本机合成示例使用 Nav2 1.3.14 和 Gazebo Sim 8.16.0。阈值为 500 ms，事件组原版两次扫描年龄为 585 和 595 ms，候选为 85 和 95 ms。第二组原版为 535 和 555 ms，候选为 17 和 37 ms。两组候选分别移动 4 和 8 mm，三项停车保护的位移均为零。

这些结果只覆盖合成时间锚点和单刚体仿真。没有回放完整实车消息流，无法证明现场根因、底盘制动距离或部署安全性。

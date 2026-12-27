# 设备能力与调查工具 · NT-009

同一套设备描述可用于导航车、机械臂或复合机器人。当前内置 ROS 2 MCAP 适配器与 Nav2 停车诊断插件。机械臂示例演示如何发现缺失的插件，尚不提供机械臂故障诊断。

## 不接硬件，先检查声明

~~~sh
uv run --locked nav2-triage device-plan examples/devices/amr.json
uv run --locked nav2-triage device-plan examples/devices/base.json
uv run --locked nav2-triage device-plan examples/devices/arm.json --json
~~~

| 设备示例 | 声明阶段的结果 | 原因 |
|---|---|---|
| [导航车](../examples/devices/amr.json) | available，5 项检查 | 声明了运动、反馈、导航、障碍检测与激光雷达 |
| [移动底盘](../examples/devices/base.json) | limited，3 项检查 | 仅检查录制、时钟与运动链 |
| [机械臂](../examples/devices/arm.json) | unsupported，0 项检查 | 缺少 moveit_diagnostics 插件 |

[设备档案](../contracts/v1/device-profile.schema.json)使用 device/v1。device_id 用于本地标识，kind 描述设备类型。平台按 capabilities、adapters、plugins 三组名称解析兼容性。类型名称本身不授予能力。设备声明不能注册 Python 函数、执行脚本或扩大运行时权限。未识别的适配器或插件会列入 issues。

[检查计划](../contracts/v1/device-plan.schema.json)中的 declaration 表示仅预览声明，recording 表示已结合录制核对。available 退出 0，limited 和 unsupported 退出 1。文件格式错误退出 2。

## 在同一份录制上比较

下面的命令在原清单旁创建新的 JSON。请在项目根目录运行，重复执行时更换输出名。

~~~sh
uv run --locked nav2-triage apply-device examples/motion/ackermann.json examples/devices/amr.json -o examples/motion/full.json
uv run --locked nav2-triage apply-device examples/motion/ackermann.json examples/devices/base.json -o examples/motion/base.json
uv run --locked nav2-triage compatibility examples/motion/full.json --json
uv run --locked nav2-triage compatibility examples/motion/base.json --json
uv run --locked nav2-triage report examples/motion/full.json -o full.html
uv run --locked nav2-triage report examples/motion/base.json -o base.html
~~~

第二次 compatibility 预期返回 review 和退出码 1。仍可运行报告。打开“报告详情”核对可用工具及未启用原因。第一份报告识别配置内的保护停车，第二份只确认速度变化并提示核实导航能力和记录。将 full.json 中 topics.observation 改为不存在的话题后重跑，观测检查会标记 missing_evidence:observation，保护停车结论随之撤回。

## 接入约束

- apply-device 将能力档案固化在 deployment.device。[apply-profile](motion.md) 管理 deployment.motion。两者可分别更新，保留对方的配置。配置参与输入摘要、证据引用和授权校验。旧清单未声明设备时继续使用原 D01 行为。
- 对显式声明的设备，nav2_d01 要求 ros2_mcap、motion_control、odometry 与运动配置。缺少基础条件时 compatibility 返回 blocked，规则和 Agent 均停止，云端预览也不会通过。仍可独立使用 inspect 查看 MCAP 目录。
- 调查工具以已注册的处理函数为上限。导航检查要求 navigation 和可解码的目标记录。观测检查要求 obstacle_detection、lidar 以及监测器和扫描记录。解码成功只代表可以检查，实际时间窗、事件顺序、传感器新鲜度仍由领域规则复核。运动检查会保留通道缺失的证据。
- 设备计划只控制调查工具和归因范围。原始本地证据仍可供工程师复核。分享报告前应检查设备标识、话题及现场数据。模型只接收现有协议允许的摘要，设备描述不会作为任意提示词发出。
- 当前插件由宿主代码显式提供。后续领域需提供解码与角色映射、可执行检查、独立判据、证据校验和样例。[NT-010](control-chains.md) 提供可配置控制链和受限工具绑定。仅增加新名称不会产生新的诊断能力。

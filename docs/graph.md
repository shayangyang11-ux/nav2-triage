# Nav2 控制链端点与 QoS 检查 · NT-013-C

在[驱动接口预检](drivers.md)之后，按现场实际的节点和重映射逐段核对控制链。输入为一次 ROS 2 图快照和一份设备接入目标。检查在工作站离线完成，不向机器人发送速度指令。

## 先看两份合成记录

在源码根目录执行。第二条命令预期退出 1。

~~~sh
uv run --locked nav2-triage chain-check examples/graph/connected.json examples/graph/target.json
uv run --locked nav2-triage chain-check examples/graph/interrupted.json examples/graph/target.json --json
~~~

同一台合成机器人上，下列两处问题可以同时存在。

| 环节 | 观察结果 | 复核方式 |
|---|---|---|
| smoothed | 平滑器提供 BEST_EFFORT，仲裁器请求 RELIABLE | 核对双方实际的 QoS 配置 |
| output | 只发现录制器订阅 /lab/drive，未发现指定底盘 | 核对底盘进程、命名空间和输入重映射 |

[检查报告](../contracts/v1/chain-check.schema.json)中的 first_blocked_role 表示按声明顺序遇到的第一处接口阻断。它不能说明停车起因或故障发生时间。上下文缺失、图发现失败或域不匹配均不会单独产生控制链归因。

## 配置与采集

1. 复制 [target.json](../examples/graph/target.json)。按[控制链约束](control-chains.md)填写 control_chain 和 topics。control_nodes.publishers 为每个链路角色指定一个发布节点全名。中间环节的发布节点同时订阅前一环节的指令。command_receiver 单独指定底盘订阅节点，允许里程计由独立估计器发布。可选 domain_id 用于检查 ROS 域。旧接入目标仍可用于 device-check，运行 chain-check 前需补齐 control_nodes。
2. 将目标文件和 [ros2_probe.py](../edge/ros2_probe.py) 复制到授权的 ROS 2 主机。确认当前终端已加载目标 ROS 环境，驱动和导航节点已启动。在设备端执行第一条命令，再将输出与对应的目标文件带回工作站执行第二条。
3. 对 nodes、QoS、映射或固件的每次变更使用新的快照文件。探针只查询目标中显式声明的话题。选择 capture-target/v1 时不查询具体驱动包，驱动包检查用 driver-profile/v1。快照中的设备别名由配置传入，不能独立证明设备身份。

~~~sh
# ROS 2 设备端
python3 ros2_probe.py target.json -o graph.json
# 工作站
uv run --locked nav2-triage chain-check graph.json target.json --json
~~~

同一个话题发现多种消息类型会阻断匹配。多个同类型发布者、重复订阅或无法确定的 QoS 值需要复核。仅比较所选发布者与指定订阅者的可靠性、持久性，方向遵循 [ROS 2 请求与提供的兼容规则](https://github.com/ros2/ros2_documentation/blob/humble/source/Concepts/Intermediate/About-Quality-of-Service-Settings.rst)。例如 RELIABLE 发布端可满足 BEST_EFFORT 订阅端。对里程计和导航等背景话题只检查发布侧。图发现具有时间窗口，短时缺失需复测。

matched 退出 0，review 和 blocked 退出 1，输入错误退出 2。matched 不证明节点已激活、数据实际到达、目标仍在执行或里程计确实反映运动。图检查也不验证 deadline、liveliness 和所有中间件策略。后续需要使用实际录制复核。单个速度话题不能充当多个控制环节。

## 复现与留档

下列两种模式使用独立输出目录，每次运行需选择新目录。offline 只使用仓库合成数据。docker 需已启动 Docker Desktop 的 Linux 引擎或 Docker Engine，并具备 Compose。首次运行可能拉取两个官方镜像。

~~~sh
uv run --locked python scripts/check_ros_matrix.py --offline --output runs/graph-offline
uv run --locked python scripts/check_ros_matrix.py --docker --output runs/graph-ros
~~~

容器模式依次在 Humble 和 Jazzy 内创建正常和异常的合成 ROS 节点，调用同一车端探针，再在工作站核对发行版和诊断结果。容器外部网络关闭、文件只读挂载、不透传硬件，节点只创建端点，不发送消息。此演练不启动 Nav2 或 Gazebo。镜像拉取由 Docker 引擎完成。

summary.json 记录各项是否符合预期。每项保存原始快照和 .check.json 报告。中断案例需准确检出两处阻断才算演练通过。容器或诊断失败返回非零，不回退到离线样例。

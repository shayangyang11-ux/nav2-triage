# ROS 2 驱动接入预检 · NT-013-B

适用于已完成[主机盘点](inventory.md)的设备。先核对底盘是否订阅目标指令、是否发布里程计，再检查导航控制链。此阶段允许 Nav2 尚未启动。驱动安装、固件适配与设备接线仍需在现场核验。

## 在工作站离线演练

只需要现有项目 Python 环境。以下文件均为合成样例，不代表任何厂商默认配置。

~~~sh
uv run --locked nav2-triage driver-check examples/drivers/mobile-snapshot.json examples/drivers/mobile.json --target examples/inventory/omni.json
uv run --locked nav2-triage driver-check examples/drivers/ipc-snapshot.json examples/drivers/ipc.json --target examples/inventory/differential.json --json
~~~

第一组的底盘、雷达接口符合要求，可选深度相机没有发布者，返回 review 和退出码 1。第二组检查指定命名空间的差速控制器、ROS 域、包索引和 MCAP 写入插件，返回 matched 和退出码 0。--target 指定既有 capture-target/v1 时，只交叉核对 output 订阅和 odometry 发布，话题及类型要与运动配置一致。完整控制链仍由 device-check 检查。

驱动接口就绪后，继续[核对导航链路两端与 QoS](graph.md)。驱动预检仅覆盖底盘侧接口。

## 一台新设备

1. 在工作站复制 [mobile.json](../examples/drivers/mobile.json)，按实际驱动改写 device_id、组件、节点全名、话题和消息类型。可参考[工控机示例](../examples/drivers/ipc.json)。device_id 是现场分配的别名，由配置传入，不能独立认证硬件身份。
2. 将配置和 [ros2_probe.py](../edge/ros2_probe.py) 复制到同一台已授权的 Linux 主机。使用已加载目标 ROS 2 发行版及驱动工作空间的系统 Python。启动驱动后运行以下命令，示例将配置命名为 site.json。无需在车端安装本项目或 Node.js。
3. 把生成的 JSON 与配置文件带回工作站，进入项目根目录执行第二条命令。保留原始快照，切换驱动或网络后使用新文件名复测。

~~~sh
# 车端
python3 ros2_probe.py site.json -o driver-snapshot.json
# 工作站
uv run --locked nav2-triage driver-check driver-snapshot.json site.json --json
~~~

探针会加入当前 ROS 域，通过 rclpy 查询清单内话题两侧的端点信息。关闭 rosout 与参数服务，不创建业务话题订阅、不发运动命令、不读消息正文、不调用参数写入。ROS 中间件仍会产生发现流量和节点自身的基础设施端点。需要在授权环境核验 DDS 权限。仅当相应驱动包位于运行探针的主机时才配置 packages，其他主机的包不在本机 ament 索引内。

子进程等待约两秒后查询，父进程等待结果上限 12 秒。快照只保存选定包的可见性、MCAP 写入器注册状态、ROS 域、节点名、消息类型、可靠性和持久性。没有启动录制。快照上限 64 KiB，最多 64 个不同话题、128 个包。超限请拆分组件。探针退出码 0 表示成功观察，1 表示无法完整观察，2 表示参数或文件错误。输出文件拒绝覆盖。

## 检查规则

- [driver-profile/v1](../contracts/v1/driver-profile.schema.json) 中 required 区分必需组件和可选组件。每个组件至少声明一个接口。types 是可接受的类型集合，node 是可选的完整节点名。给底盘指令订阅者指定节点名，避免把录制器或可视化工具当作驱动。domain_id 和 distributions 可按现场要求限制。
- [driver-snapshot/v1](../contracts/v1/driver-snapshot.schema.json) 区分未观察、观察后为空、方向不符、节点不符与类型冲突。包查询失败时保留未知。require_mcap 为 true 且未确认写入器注册时阻断检查。仅检查驱动时可以设为 false，此时保留提示。
- [driver-check/v1](../contracts/v1/driver-check.schema.json) 的 blocked 表示缺少必需证据或配置冲突，review 表示需要核对可选项、多端点或身份，二者均返回 1。输入错误返回 2。matched 仅表示这次观察与声明匹配。图发现受网络和时间影响，缺失需复查。QoS 数值仅供复核。消息到达率、实际反馈来源、底盘执行和文件写入均需另行验证。

## 可选的 Docker Compose 自检

在已具备 Linux 容器和 Docker Compose 的工作站执行。首次运行需获取 [ROS 官方镜像](https://github.com/docker-library/official-images/blob/master/library/ros)。两个环境按需独立启动，无需同时运行。

~~~sh
docker compose -f compose.ros.yaml run --rm humble
docker compose -f compose.ros.yaml run --rm jazzy
~~~

[Compose 配置](../compose.ros.yaml)仅挂载探针和自检脚本，关闭容器外部网络，不透传设备，根文件系统只读。容器内部创建本地合成 String 发布端与订阅端，检查探针能否发现两者并过滤其他话题，不发送业务消息。它不验证宿主机 USB、真实 DDS 网络或硬件驱动。镜像使用官方发行版标签，正式回归前再锁定验收过的镜像摘要。

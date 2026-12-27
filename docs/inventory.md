# Linux 设备盘点与接入检查 · NT-013-A

在更换系统、驱动或 USB 接线之前保存一份基线，再用相同别名采集第二份。车端脚本只依赖 Linux 和 Python 3.6 以上标准库，工作站沿用项目的 Python 3.12 环境。真实文件建议放在工作站的 runs/ 下，勿提交到公开样例。

## 现场步骤

1. 将 [inventory.py](../edge/inventory.py) 单独复制到设备的可写目录。在原系统普通用户终端运行，不需要 sudo。lab-01 是自行分配的设备别名。每台设备使用不同别名。

~~~sh
python3 inventory.py lab-01 -o before.json
~~~

2. 把 before.json 复制回工作站。设备盘点只记录元数据。另行备份系统介质、工作空间、启动文件、标定和串口规则，验证可恢复后再换系统。根分区所在介质不能证明引导程序位置，也不能排除另有存储设备。
3. 在授权的 ROS 网络、已加载 ROS 环境且相应驱动正在运行的终端，按需查询发布者。新系统使用同一设备别名。无需发出运动命令。旧系统也可以用不同文件名记录 ROS 1 发布者供人工核对。

~~~sh
python3 inventory.py lab-01 --graph -o after.json
~~~

默认模式不查询 ROS 网络。显式加入 --graph 后根据 ROS_VERSION 运行 rostopic list -v 或 ros2 topic list -v --include-hidden-topics --no-daemon。该选项会参与图发现，导出的文件含所有可见发布话题名、类型和发布者数量。请核对网络授权与话题名中的现场信息。工具不打开串口、不采集设备序列号、账号、网络地址或消息正文。图查询限 12 秒和 1 MiB 输出。图不可用仍可保留主机信息。快照超过 64 KiB 时改用默认模式。-o 拒绝覆盖，文件名每次换新。

4. 进入工作站的源码根目录执行。以下示例均为合成数据，可直接运行。将输入路径替换为自己的快照即可进行盘点和比对。

~~~sh
uv run --locked nav2-triage device-check examples/inventory/before.json
uv run --locked nav2-triage device-check examples/inventory/after.json --baseline examples/inventory/before.json
uv run --locked nav2-triage device-check examples/inventory/after.json --target examples/inventory/omni.json --baseline examples/inventory/before.json --json
uv run --locked nav2-triage device-check examples/inventory/ipc.json --target examples/inventory/differential.json
~~~

## 更换硬件及软件栈

- [host-inventory/v1](../contracts/v1/host-inventory.schema.json) 保存采样时的 Linux 信息。主机型号优先取设备树，其次取 DMI，缺少时允许未知。根分区通过挂载设备号查 sysfs。SD 和 MMC 之外的介质、映射卷或缺少 sysfs 时返回 unknown。/opt/ros 目录和当前终端加载的 ROS 环境分开记录。时间来自主机，未校时会影响先后顺序判断。
- [capture-target/v1](../contracts/v1/capture-target.schema.json) 由工程师按现场接线和控制链编写。复用[设备能力](devices.md)、[运动配置](motion.md)和[控制链](control-chains.md)。同一控制链内每个角色需要独立的完整话题名。按需声明导航、扫描、监测器、TF 或日志。声明的每一个话题都要检查。独立于 USB 的网络底盘可省略 serial_ports。
- [全向底盘示例](../examples/inventory/omni.json) 使用三个运动角色和一个指定 USB 位置，里程计来源保持 unknown。[工控机示例](../examples/inventory/differential.json) 使用四段链路和独立命名空间。阿克曼、滑移转向及厂商消息由 motion/v1 配置。机械臂可使用通用盘点，当前 D01 目标检查只面向移动底盘。
- serial_ports 按逻辑角色指定 Linux USB 拓扑位置和 VID:PID，要求该位置恰好一个串口。位置会随控制器枚举或布线变化。两个同型号设备对调时即使编号相同也无法证明身份，需要人工核对驱动配置和实际接线。USB 映射不覆盖板载 UART、CAN 或以太网。
- 目标文件与快照的 device_id 必须相同。此字段用于关联，不能认证设备身份。配置不运行任何用户提供的命令或插件。

## 如何读报告

[输出契约](../contracts/v1/inventory-check.schema.json) 中 plan 仅描述软件已注册的工具。status 单独描述指定目标的匹配结果。

| 状态 | 退出码 | 处理 |
|---|---|---|
| inventory_only | 0 | 未提供目标。查看变化和提示，尚未判断是否可采集 |
| matched | 0 | 声明的接口与观察到的发布者匹配，继续检查 QoS 和实际数据 |
| review | 1 | 复核串口、时钟、里程计来源或多个发布者。候选话题仅供人工比对 |
| blocked | 1 | 缺少必需角色、环境、发布者，或类型、串口、插件不符。候选列表为空 |
| 输入错误 | 2 | 检查别名、重复话题、字段名和文件格式 |

观察到发布者不能证明消息正在到达，也不能证明反馈由编码器产生。matched 不代表 MCAP 插件、权限隔离、QoS、时间同步或运动安全已通过验收。候选列表只含显式声明的话题。此工具不启动录制，后续仍需用真实 ROS 2 MCAP 执行 compatibility 和 preflight。

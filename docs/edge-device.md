# EA-005 · ROS 2 设备观测与 NT 工单

设备端也可以使用 [EA-006 单文件部署包](edge-service.md)管理已登记设备和一次性任务。两种入口共用以下工单导入与复核流程。

同一条扫描告警在不同机器人、不同运行中都可能出现。工作站按设备、采集任务、最终状态和 MCAP 摘要核对告警来源，再将它关联到具体的工单版本与调查。NT 诊断仍使用原始录制，模型结果只作为排查线索。

## 先在工作站回放

使用项目锁定环境，输出到空间充足的新目录。内置案例采用 NT-013 的磁盘余量保护，建议至少留出 512 MiB。以下命令无需 ROS、实车或模型服务。

```shell
uv run --locked python -m scripts.edge_station --demo --output runs/device-review
uv run --locked nav2-triage serve --db runs/device-review/workbench.sqlite --port 8766
```

打开 `runs/device-review/index.html`。内置样例在合成的 A03 录制中跳过一段扫描到达，端侧产生断流提示。页面显示两个传感器的输入计数、进程队列峰值、响应延迟、留存话题和工单 ID。通过「查看独立调查报告」打开 NT 报告。工作台数据库和结果保存在同一输出目录。

## 已有采集任务的设备接入

1. 按已有 NT-013 流程核对本机策略、目标文件和任务摘要。把 `edge/` 的 Python 文件及已核准的模型 JSON 放在设备上，先执行[独立进程自检](edge-runtime.md)。Linux 设备需要 Python 3.10 或以上、ROS 2、相应消息包和可用的 MCAP 写入器。工作站仍使用项目的 Python 3.12 环境。
2. 采集任务需要将 `observation` 绑定到 `sensor_msgs/msg/LaserScan`，将 `odometry` 绑定到 `nav_msgs/msg/Odometry`。话题路径来自目标文件和本机白名单，换底盘或命名空间时无需修改模型。其他类型的传感器需要相应特征适配器。目前没有为相机、点云或 IMU 套用扫描模型。
3. 在原有的 `python3 -m edge.record` 命令中追加下列两个参数。省略这两个参数即沿用原本的采集行为。已有任务、策略、ROS 域、发布者、时长、磁盘和录制窗口检查继续生效。

```shell
--edge-model examples/edge/logit-v1.json --edge-sha256 fb9ef0d6f7231ef0f4d3be7dade8601ce1f72f30659f2331602b3400cfe39094
```

采集器复用已有订阅，读取扫描消息开头的时间戳，记录最近一次更早的里程计接收时刻。推理子进程只接收数值。模型不增加 ROS 订阅，不发送运动指令，不触发或改变截取窗口。按采集单调时钟轮询，空闲间隔为 100 ms，执行器延迟时不补造历史采样。

在设备上另开终端，以实际输出目录替换 `capture`。

```shell
python3 -m edge.health capture --watch
```

心跳约每秒更新一次。查看 `sensor_age_ms`、输入帧数、提交和完成次数。录制中的心跳超过三秒未更新会显示 `stale`。该命令依赖本机单调时钟，只在采集主机上使用。心跳不作为封存凭据。

## 将录制和告警交给工作站

采集完成后保留整个采集目录、生成该任务的 `task.json` 和原始 `target.json`。另行保存设备终端打印的 `edge-sha256`。这是按项目规范对 `edge.json` 内容计算的摘要，与模型权重摘要不同。应从可信渠道获取，摘要本身不能证明发送者身份。把实际摘要替换到以下命令中。

```shell
uv run --locked python -m scripts.edge_station --capture capture --task task.json --target target.json --edge-sha256 <设备观测摘要> --output runs/site-review
uv run --locked python -m scripts.edge_station --verify runs/site-review --edge-sha256 <设备观测摘要>
```

- 工作站先核验原始录制和标准归档，再校验设备观测、话题映射、时钟、模型状态和输入计数。错配或文件被修改时拒绝关联。模型缺失、类型不适配、推理中断时保留降级原因，`alerts` 为 `null`。推理正常但没有告警时为 `[]`。
- `edge.json` 单独保存，原始 NT 交接 ZIP 格式不变。缺少设备观测时仍可走原采集导入流程。不要将模型文件、未核对的告警或心跳塞入交接 ZIP。
- `link.json` 保存归档、观测、工单、版本与调查的关联。复核命令还会读回本地工作台记录并重新生成页面进行比对。请使用相同代码版本。原始模型时间相对采集开始，精度为毫秒。开启窗口截取时，模型可以看到未留存的历史，所以另行标出告警是否落在留存时间范围内。该标记不证明存在对应帧，更不能单独确定根因。

## Jazzy 联调范围

工作站用 `python -m scripts.ros2_edge_smoke prepare <新目录>` 生成隔离测试任务。测试发布者仅在独立网络命名空间内运行，只允许回环网卡、域 87 和 `/ea_fixture/` 命名空间。以下示例在配置好 Jazzy 的 Ubuntu 上从项目根目录执行，目录参数需指向同一测试任务。

```shell
unshare -Urnipf bash -c 'ip link set lo up && source /opt/ros/jazzy/setup.bash && ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=87 FASTDDS_BUILTIN_TRANSPORTS=UDPv4 python3 -m scripts.ros2_edge_smoke exercise runs/edge-fixture'
```

测试发布器产生零速度消息、合成里程计与扫描，并注入时间戳冻结和断流。采集进程始终只读。已在 WSL Ubuntu 24.04 和 ROS 2 Jazzy 上跑通。样例未提供导航任务状态和碰撞监控响应，预检显示资料不完整。尚未验证 ROS 2 Humble、实际 ARM64 板卡、真实底盘负载或车辆运动。

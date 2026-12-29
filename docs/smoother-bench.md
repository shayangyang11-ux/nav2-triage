# P2-G · 升级速度平滑器以后，同戳输出还会出现吗？

[Nav2 #5857](https://github.com/ros-navigation/navigation2/issues/5857) 报告了多帧速度指令共用时间戳。[原始附件](upstream-tickets.md)只记录了一路输出。[Jazzy 改动 #5858](https://github.com/ros-navigation/navigation2/pull/5858) 新增 `stamp_smoothed_velocity_with_smoothing_time`，默认关闭。本实验分别改变代码版本和生效参数，检查升级能否改变实际输出。

## 本机实跑

Ubuntu 24.04 / ROS 2 Jazzy，使用本机 nav2_util 1.3.14。每次启动独立的上游 C++ 生命周期节点，开启 TwistStamped，采用 OPEN_LOOP。观察器同时订阅输入和输出。每组发布 60 条指令，20 Hz，线速度在 0.45 和 0.10 m/s 间切换，每段 300 ms，共 10 段。平滑器目标 50 Hz。三组采用相同速度序列和计划间隔，系统时钟和定时器相位各自独立。

| 组别 | 生效值 | 输入 / 输出 | 相邻同戳 | 其中速度变化 | 最大录制时刻与消息头之差 |
| --- | --- | ---: | ---: | ---: | ---: |
| [修复前](https://github.com/ros-navigation/navigation2/blob/943d330bbdc9d55f161eaeb21718f8d6cc8c1b32/nav2_velocity_smoother/src/velocity_smoother.cpp#L313) parent | 未声明 | 60 / 150 | 90 对 | 42 对 | 43.97 ms |
| [修复后](https://github.com/ros-navigation/navigation2/blob/77d6579c8e80085f033ee2dbacd62a6aedfe8cab/nav2_velocity_smoother/src/velocity_smoother.cpp#L318-L329) default | 默认 false | 60 / 150 | 90 对 | 42 对 | 43.75 ms |
| 同一修复版 enabled | 显式 true | 60 / 150 | 0 对 | 0 对 | 1.11 ms |

表中为一次完整采集。每组 150 帧形成 149 对相邻输出。重复次数和速度变化次数随调度变化，验收不要求复刻表中数字。三组在每一段末尾都达到了目标速度。

**部署含义**　只升级代码仍保留原始指令的时间。显式开启参数后，本次观测的平滑输出时间戳严格递增。录制与消息头的差值受时间戳语义影响，不能当作传输延迟或性能提升。若下游依靠消息头判断原始指令的新鲜度，应先核查下游超时逻辑并保留原始输入时间。本实验没有验证超时停车行为。

**证据边界**　前两组的重复对都被[跨节点溯源](stamp-trace.md)标为 `single_input`。两次输出之前最近的输入相同，单靠这对输出无法区分重采样与漏录。结合采集程序、参数回读、源码和三组对照，才能验证这次实验中的机制。没有底盘输出、里程计、Gazebo 或实车，三组停车判断均为 `inconclusive`。这是一项组件级回归，未还原报告人整套环境，不能据此估计 Agent 命中率。

## 复跑

在仓库根目录操作。采集端使用 Ubuntu 24.04 普通用户、ROS 2 Jazzy、nav2_util 开发头文件、rclcpp_components、rclpy、rosbag2_py 和 MCAP 存储插件，需具备 CMake、C++17 编译器、ip、prlimit 和未特权用户命名空间。Windows 可通过 WSL 执行。

```powershell
wsl.exe -d Ubuntu-24.04 -- /usr/bin/python3 -B -m scripts.smoother_bench.capture runs/p2g/new --fetch
python -m scripts.smoother_bench.evaluate runs/p2g/new
python -m scripts.smoother_bench.evaluate runs/p2g/new --verify
nav2-triage stamp-trace runs/p2g/new/default/manifest.json
```

Linux 下第一行从 `/usr/bin/python3` 开始执行。后面三行用项目开发环境。采集只接受新目录，失败时先看 `capture.log`。下载只发生在显式指定 `--fetch` 时，每个版本读取入口、实现和头文件。也可用 `--source runs/p2g/source` 指向本地缓存，下面的 `before/` 和 `after/` 分别对应两个版本的 `nav2_velocity_smoother/` 目录。两条路径都逐文件核对[固定摘要](../scripts/smoother_bench/protocol.py)。

采集程序仅把已校验的文件和项目内构建脚本放入临时目录。编译和 ROS 运行位于独立网络、IPC、PID 和用户命名空间，只有回环网卡，使用专用话题，限时 180 秒。隔离失败直接退出。不要绕过启动脚本在机器人上运行 worker。依赖来自本机 Jazzy，未安装或替换系统平滑器。回调使用本机系统时钟记录接收时刻，MCAP 的 publish 字段不作为独立发送观测。

## 复核与失败条件

- 打开 `review.html` 查看时间曲线。各组 `manifest.json` 和 `motion.mcap` 可直接交给工作台。仅声明实际录到的两路话题，未映射的角色保持缺失。
- `capture.json` 绑定两个版本、构建脚本摘要、二进制摘要、运行参数和录制摘要。两组修复版必须使用同一二进制。回执供本地一致性检查，没有第三方签名。
- 要求每组速度输入序列一致，输入相对计划偏差 ≤ 10 ms，输出 143–157 帧，首尾覆盖偏差和最大相邻输出间隔 ≤ 45 ms。每段末 80 ms 至少两帧且均在目标速度的 0.000001 m/s 内。禁止时间倒退、未来消息头和不可比较的时钟。这些容差只用于该实验。
- 前两组要求输出时间戳集合与输入一致且存在同戳变速。开启参数后要求无重复、最大录制与消息头差值小于 25 ms。逐对计数须与平台溯源统计一致。数据质量失败会停止评估，行为与预期不符会生成未通过报告并返回非零退出码。
- `review.json` 保存各组计数及首个匹配帧的通道内序号。用同一版脚本执行 `--verify`，从原始 MCAP 重算清单、JSON 与 HTML，逐字节核对，无需联网或 ROS 环境。缺文件或内容不一致时不会覆盖旧结果。

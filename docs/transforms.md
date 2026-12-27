# NT-011-C · 停车时刻的坐标变换取证

导航仍在执行，Collision Monitor 报告无效观测源。激光扫描未超时，附近有一条 TF 错误日志。先查录制能否重建这次坐标变换，再决定应补录变换、查时钟，还是核对节点接收情况。所有计算在本地完成。

## 复现一组工单

在源码根目录运行以下命令，评测输出使用新目录。试用包用户可直接打开 demo/index.html。

~~~sh
uv run --locked nav2-triage transforms examples/transforms/covered.json --json
uv run --locked nav2-triage report examples/transforms/future.json -o future.html
uv run --locked python -m evals --output runs/tf-demo --followups
~~~

在“时序变换链”面板中查看源帧、目标帧、查询时刻和每条边的覆盖范围。点击证据定位到原始消息，数组下标从 0 开始。“查看变换证据”保留纳秒原值。单独命令的 [JSON 契约](../contracts/v1/transform-check.schema.json)包含输入摘要、录制摘要和运行编号。退出码 0 表示可计算，1 表示未得到完整位姿，2 表示输入错误，3 表示处理错误。

| 合成工单 | 核查结果 | 关键证据 |
|---|---|---|
| covered | available | 1960 ms 的激光观测，经 odom 转到 1985 ms 的底盘坐标系。动态边覆盖 1940 至 1990 ms |
| future | future_extrapolation | 换成 1994 ms，事件前最新样本只到 1990 ms。2005 ms 才录到的消息不能补缺 |
| past | past_extrapolation | 最早动态样本在 1970 ms，晚于扫描时间 |
| broken | disconnected | 传感器支架连接到孤立的父帧，无法到达 odom |
| gap | sampling_gap | 两个插值端点相隔 50 ms，超过工单指定的 25 ms 上限 |
| latest | available | 两条动态边分别更新到 1970 和 1990 ms。两边统一查询 1970 ms |
| unknown | missing_context | 开启底盘运动补偿，但未提供实际目标时刻。保留缺口 |

这七项从 A05 派生，使用四份合成 MCAP，独立工单样本总数仍为 12。脚本 Agent 在六次工具执行内完成核查，七项主判断均保持 invalid_source_unresolved。录制侧可计算削弱了“录制缺少变换”的假设。实际节点仍可能因接收顺序、缓存、时钟或等待超时而查询失败。录制侧缺数据也不能证明节点缺数据。

## 接入条件

以 [covered.json](../examples/transforms/covered.json) 和 [shift.yaml](../examples/transforms/shift.yaml) 为模板。沿用设备、运动接口、无效源调查和 [Jazzy 部署快照](configuration.md)。只有显式配置 deployment.transform_query 才启用本检查。

~~~json
{
  "schema_version": "nav2-tf/v1",
  "include_static_history": true,
  "max_interpolation_gap_ns": "80000000",
  "target_time_ns": "1985000000"
}
~~~

- 在 topics 中映射 tf 和 tf_static，消息类型为 tf2_msgs/msg/TFMessage。确认动态变换和扫描使用与录制时间可比的时钟，分别设置 role_clocks.tf 和 role_clocks.observation 的 domain、source、header_on_log_clock。无法确认时保留未知。
- 仅使用录制时间严格早于监测事件的变换。示例截止为 1995 ms。动态样本限于事件窗和 history_ns。include_static_history 默认关闭，打开后可读取更早的静态消息，包括示例中 850 ms 发布的安装外参。静态时间戳可为零，动态零时间戳拒绝参与计算。
- 根据 [Nav2 Jazzy 的 Source](https://github.com/ros-navigation/navigation2/blob/jazzy/nav2_collision_monitor/src/source.cpp#L126-L146) 和 [变换调用](https://github.com/ros-navigation/navigation2/blob/jazzy/nav2_util/src/robot_utils.cpp#L87-L132) 选择查询方式。base_shift_correction 开启时，先按扫描头时间从传感器转到 odom_frame_id，再按 target_time_ns 转到底盘。目标时刻应取自实际调用记录，必须位于扫描头时间和监测事件之间，包含端点。缺失时不拿停车时刻替代。人工指定的对照时间只能用于条件分析。
- 关闭补偿时省略 target_time_ns，取路径中所有动态边的最新公共时刻。纯静态路径无需时间。没有公共区间时不输出位姿。节点的 transform_tolerance 是等待容差。max_interpolation_gap_ns 是调查者指定的正整数纳秒字符串，限制插值两端的间距。两者均不能授权外推。
- 一次调查最多接收 10000 条映射消息、32768 个变换，每条 TFMessage 最多 128 个变换，每侧祖先路径最多 64 条边。仅处理可信的已写完录制。对同一子帧切换父帧、混用静动态定义、同刻矛盾位姿、环路和非法数据采取保守拒绝策略。当前没有模拟发布者竞争、缓存淘汰、DDS 传输与调度。多源条件下只核对已匹配的扫描链，保留其他来源的可能性。

## 原生 tf2 对照

在已加载 ROS 2 Jazzy 环境、可导入 tf2_py 和 geometry_msgs 的终端，用该环境的 Python 运行以下命令。试用包内将 runs/tf-demo 替换为 demo。常规调查和合成评测无需安装 ROS。

~~~sh
python scripts/compare_tf2.py runs/tf-demo/transforms
~~~

[对照脚本](../scripts/compare_tf2.py) 从报告快照读取解码后的变换，按夹具预定义截止时刻写入原生 [BufferCore](https://github.com/ros2/geometry2/blob/jazzy/tf2/src/buffer_core.cpp)，独立指定帧和时间。它核对查询语义与数值，共用 MCAP 解码结果。插值参考 [tf2 时间缓存](https://github.com/ros2/geometry2/blob/jazzy/tf2/src/cache.cpp#L108-L213)。另有解析期望值用于常规离线评测。

dev13 在 Windows 使用 [RoboStack Jazzy](https://robostack.github.io/jazzy.html) 的 tf2 和 tf2_py 0.36.23 原生扩展对照。此机未安装完整 rclpy，对照进程将 rclpy.time.Time 映射到 builtin_interfaces.msg.Time，仅适配时间对象。未启动节点。covered 平移误差为 5.2×10⁻¹⁸ m，四元数按等价正负号取最小距离为 1.39×10⁻¹⁷。latest 的时间戳和位姿一致。past、future、broken 三项错误类别一致。gap 中原生库允许插值，本项目按工单上限拒绝给出位姿。unknown 缺少查询时间，跳过原生调用。

## 模块与扩展

| 模块 | 责任与扩展边界 |
|---|---|
| adapters/recording/transforms.py、domain/transforms.py | 从 ROS 消息解码为带时间的子帧到父帧变换，保留消息引用和数组下标。其他录制格式可复用领域契约 |
| diagnostics/rigid.py、transform_tree.py | 三维刚体合成、求逆、平移线性插值、四元数最短弧球面插值。按子帧建索引，整数纳秒二分查找。无 ROS 和模型依赖 |
| diagnostics/transforms.py | 根据停车事件、扫描、配置和时钟构造查询。接入其他机器人任务时，单独实现该任务的查询条件 |
| application/tools.py、report.py | 由宿主决定 inspect_tf_chain 是否可用，和日志、扫描历史共享一次追查机会。回执保留摘要和最多 16 个证据引用，本地报告重算并比对完整附件 |
| adapters/models/disclosure.py、interfaces/report/transforms.js | 云端仅新增状态、计数与临时引用。坐标值、帧名、绝对时间和摘要指纹留在本地。导出报告包含现场数据，分享前需脱敏 |

后续现场验证需同时保留查询参数、节点接收与查询结果、同段 MCAP 和部署快照。分别统计录制缺失、节点查询失败和两者不一致的工单。

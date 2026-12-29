# P3-B · 监控端什么时候订阅，会改变代价地图故障吗？

[Nav2 #6267](https://github.com/ros-navigation/navigation2/issues/6267) 描述了导航启动后打开监控端却拿不到完整底图的现象。根据 [P3-A 预设条件](p3-case-selection.md)，在固定地图几何参数、启用增量的同一组输入下，分别让读者在第一次发布前或发布后加入。

## 实跑结果

每种实现独立运行 5 对，每对含一次提前订阅、一次迟到订阅。下表计数要求消息内容和数量同时正确。增量、恢复两列覆盖全部 10 次启动。

| 发布实现 | 提前收到两路底图 | 迟到收到两路底图 | 单格增量 | 改尺寸后恢复 | 判定 |
| --- | --- | --- | --- | --- | --- |
| [修复前](https://github.com/ros-navigation/navigation2/blob/c92ea2fd9008f50c0ec8447610800214b2a0dafb/nav2_costmap_2d/src/costmap_2d_publisher.cpp) | 5/5 | 0/5 | 10/10 | 10/10 | 迟到时两路底图都缺失 |
| [Jazzy #6331](https://github.com/ros-navigation/navigation2/pull/6331) | 5/5 | 5/5 | 10/10 | 10/10 | 通过 |
| 人工改动，仅显示通道保留首帧 | 5/5 | 0/5 | 10/10 | 10/10 | 迟到时显示正常，原始底图缺失 |
| 人工改动，每轮强发完整地图 | 5/5 | 5/5 | 0/10 | 10/10 | 画面可见，丢失增量能力 |

40 次独立启动，全部具备判定条件。前两组使用上游固定版本。后两组从同一修复版各替换一处条件，见[变更锚点](../scripts/costmap_bench/protocol.py)。只有上游修复版满足全部行为要求。实验总体通过表示四组均呈现预设行为。

**排查建议**　先记录首轮发布前后的匹配数，再引入完整地图订阅者。如果提前启动的录制器订阅了相应话题并已匹配，它可能掩盖问题。本次用独立 ROS 读者改变订阅时序，未运行 RViz 或录制器。两路都缺失但单格增量与改尺寸恢复正常，足以否定“发布器始终没工作”的解释。

## 在无 ROS 的电脑复核

在开发源码根目录使用 Python 3.12，无需模型、网络或第三方依赖。HTML 输出使用新文件名。

~~~sh
python -m scripts.costmap_bench.evaluate evals/p3/k7 --verify --html k7.html
~~~

- [采集清单](../evals/p3/k7/capture.json)包含固定输入、采集代码、四个二进制的摘要及 Jazzy 依赖版本。[逐轮观测](../evals/p3/k7/trials.jsonl)保存匹配数、阶段顺序、观测时长、消息类型、区域和全部栅格值。首轮迟到对照可直接比较第 5、6 行。
- 离线评分先按观测判定行为，再比较对应组的预期。`--verify` 重算并逐字节核对[评分回执](../evals/p3/k7/review.json)。`matched_pairs` 是与预设行为一致的轮数，`accepted_repairs` 才是两种订阅时序下全部检查通过的实现。更新采集器后复核历史批次需要对应版本源码。摘要用于一致性检查，没有第三方签名。
- 读者未匹配、观测不足、进程异常均不能当作复现。重复轮次、输入或回执不一致直接报错。采集进程超时或构建失败时整批不验收。实验不通过返回非零退出码。

## 独立采集

本次使用 WSL Ubuntu 24.04、ROS 2 Jazzy、nav2_costmap_2d 和 nav2_util 1.3.14、rmw_fastrtps_cpp 8.4.6。原工单使用 CycloneDDS 和 1.3.12。本次只编译两个提交中的发布器实现与对应头文件，其余依赖复用本机 Jazzy。结论限于该组件及观测窗口，未覆盖完整导航栈、实车或其他 DDS 实现，也未比较 Agent。

需要普通用户、可用的非特权用户命名空间、ip、prlimit、CMake、G++、rclpy 及相关消息和 Nav2 开发包。仓库根目录下执行，目标目录必须尚不存在。

~~~powershell
wsl.exe -d Ubuntu-24.04 -- /usr/bin/python3 -B -m scripts.costmap_bench.capture runs/p3b/new --fetch
python -m scripts.costmap_bench.evaluate runs/p3b/new --html runs/p3b/new/index.html
python -m scripts.costmap_bench.evaluate runs/p3b/new --verify
~~~

Linux 直接从 `/usr/bin/python3` 开始执行。可用 `--source runs/p3b/source` 替换 `--fetch`。缓存布局为 `before/nav2_costmap_2d/` 与 `after/nav2_costmap_2d/` 下各放[清单](../evals/p3/references.json)所列头文件和实现。两种途径均先校验 SHA-256。临时构建仅在隔离的网络、用户、IPC、PID 命名空间内运行，只有回环接口，批次限时 360 秒。不要单独在车端运行 worker。构建失败查看输出目录的 `capture.log`。

## 观测协议

1. 每次启动使用不同 ROS 域和全新的 C++ 发布器、Python 读者进程。编译时重命名实验类，避免链接到系统同名实现。仅探针使用 GCC 访问选项读取四个发布端匹配数，不改动上游匹配逻辑。
2. 首次发布 3×2 地图，(1,0) 放置代价值 254，显示值 100。提前组发布前已匹配。迟到组首轮调用前后必须均为零读者，返回后才创建订阅。读者使用 Reliable、Transient Local，等待双向匹配最多 4 秒。历史帧只在第二次发布前统计。
3. 将 (2,1) 改为 253，要求只收到对应单格增量，显示值 99。再将地图变为 4×2，检查两路新底图及 (3,1) 的障碍。每阶段匹配后至少观察 500 ms。超过窗口的消息可能影响后续阶段，窗口内缺帧不等于无限等待后仍然缺帧。
4. 当前是已知故障的人工参考实验。后续比较调查策略时须隔离修复源码、错误改动、评分端和归档，不能把公开案例作为独立盲测样本。

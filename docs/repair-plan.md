# NT-016-B · 从重复帧头追到待复核的发布代码

取得明确复核位置后，可继续[预览隔离补丁](repair-patch.md)。补丁阶段额外核对首次缓存逻辑和订阅回调。

适用于调查扫描数据仍在到达、帧头时间却连续不变的停车事件。先看[离线修复建议](repair-advice.md)，再核对哪个发布函数可能改写了帧头。工具不执行项目代码，不连接 ROS，不调用云端模型。

## 复跑示例

在仓库根目录使用已安装的 CLI 与本地 Git。第一次运行时选择一个新目录。旧版示例没有 `publisher` 分支，已有报告也不会被覆盖。

```powershell
python scripts/make_project_example.py runs/source-review
nav2-triage launch-trace examples/configuration/single.json runs/source-review --revision publisher --launch launch/monitor.launch.xml --plan-source src/scan_bridge.py --html runs/source-review.html --json
```

在合成录制中，连续 6 帧使用相同时间戳，事件时扫描年龄为 585 ms，超时阈值为 500 ms。示例分支独立演示一条可能的发布路径。没有证据证明该分支生成了这段录制。

| 检查 | 示例结果 |
| --- | --- |
| 话题来源 | 从工单证据得到 `/demo/scan`。监测节点 `/demo/collision_monitor` 订阅这个话题 |
| 发布声明 | [示例源码](../examples/configuration/publisher/scan_bridge.py) 第 10 行在 `/demo/scan_bridge` 下创建发布者 |
| 消息传递 | `ScanBridge.forward` 第 17 行用 `self.first_stamp` 覆盖帧头，第 18 行发布同一个参数 |
| 复核前提 | 先确认事发部署、实际重映射、输入采集时间和时钟。确认旧值复用后，在隔离副本中验证保留采集时间的方案 |
| 后续验收 | 保留原有保护参数。复现停车、同输入恢复、正常运行、断流、过期帧、障碍物六项都要检查。失败时丢弃隔离变更 |

两种反例可直接替换上述参数复跑，另选 HTML 文件名。

- 把 `--plan-source` 的值换为 `src/scan_adapter.py`。所选文件缺少发布声明，报告请求补充源码。
- 把启动参数换为 `--launch launch/monitor.launch.py --share demo_bringup=.`。超时被放宽，先复核保护设置，跳过源码读取。

## 接入自己的工程

`--plan-source` 隐含 `--advice`，可重复指定 1 至 8 个仓库相对路径。只读同一提交里的普通 Python 文件，单文件上限 256 KiB，总计 512 KiB。只看声明范围，无法发现未选文件中的竞争发布者。配合 `--runtime` 时使用对应部署的真实读回。示例旧读回绑定 `overrides`，直接搭配 `publisher` 会触发版本冲突。

当前识别直接导入的 `Node` 和 `LaserScan`、字面量节点与话题、构造函数内直接创建的发布者，以及同一方法中相邻的成员时间戳赋值和发布语句。静态名称未应用运行时重映射。动态构造、别名、跨函数传递及 C++ 不在本版覆盖范围。静态匹配无法证明运行时调用关系或时间戳值的来源。

## 报告与边界

[repair-plan/v1 契约](../contracts/v1/repair-plan.schema.json) 保留完整建议、源码索引、Harness 记录与可选复核目标。CLI 重新读取输入，不把导入的 JSON 作为修改授权。

| 状态 | 处理 |
| --- | --- |
| `review_target` | 在选定范围内得到唯一待复核赋值行。按提交、文件与行摘要复核 |
| `request_source` | 查看最后一次工具返回的 `finding`。核实缺失、歧义或动态声明，以及无法确定的消息流 |
| `advice_gate` | 查看上游建议及缺口。没有读取指定源码，也没有启动规划器 |
| `planner_failed` | 查看 `trace.reason`。没有通过核验的目标，退出码为 3 |

本地脚本规划器在同一次运行中最多走 4 步、执行 3 个只读工具，每步上下文上限 4096 字节。输入包括数字、分类、匿名摘要和证据引用。宿主分别核对事件、发布者及赋值证据，限制动作和回归要求。路径、符号名与话题保留在本地报告中，分享前检查。退出码 1 表示待复核，2 表示输入不适用，0 表示无需复核。本阶段不生成补丁，也没有执行回归实验。

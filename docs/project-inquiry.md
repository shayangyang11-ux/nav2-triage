# EA-015 · 跨文件停车调查

适合处理一类具体工单。激光扫描持续到达，但采集时间戳重复，工单记录的帧龄已经超过保护阈值。工程师需要区分启动配置是否改变超时判定、发布器是否可能复用旧时间，以及下一次应该抓哪两路数据。

工具读取已有的本地 Git 提交。无需把项目加入演示目录或登记源码摘要。使用受信任的本地仓库、工单与显式选择的 Python 模块。不会导入或运行目标包、切换工作分支、访问设备或调用云端模型。

## 复现两种导入关系

在仓库根目录用开发环境执行，Git 需可用。示例生成器只在新目录里创建合成仓库。

```powershell
python -m scripts.make_project_example runs/ea015-project --modules
$selection = @(
    "examples/configuration/single.json", "runs/ea015-project",
    "--launch", "launch/monitor.launch.py", "--share", "demo_bringup=.",
    "--source-root", "src", "--entry", "sensor.bridge",
    "--module", "sensor.routing", "--module", "sensor.clock",
    "--module", "sensor.original", "--module", "sensor.diagnostics"
)
python -m scripts.investigate_project @selection --revision split-cache --output runs/ea015-cache
python -m scripts.investigate_project @selection --revision split-original --output runs/ea015-original
python -m scripts.investigate_project @selection --revision split-cache --readback examples/configuration/runtime/py-readback.json --output runs/ea015-conflict
python -m scripts.investigate_project @selection --revision split-cache --output runs/ea015-cache --verify
```

打开各目录的 `index.html` 查看取证建议。`inquiry.json` 保存提交号、文件摘要、行号、工具回执与证据引用。`launch.json` 保存启动参数来源和同一录制上的对照。核验时使用相同参数和输出目录，建议用报告内的完整提交号代替分支名。三份文件逐字节复核，未签名，无法证明输入材料来自实车。退出 0 仅表示生成或核验成功。证据不符或输入错误返回 2。

## 接入另一份工程

- 第一个参数是包含 MCAP 引用、监控节点绑定和参数快照的工单。第二个参数是带有本地 .git 目录的仓库。指定 `--revision`、监控启动文件 `--launch`，必要时用 `--share 包名=仓库内目录` 映射启动文件引用。只解析已有静态启动解析器支持的 XML 和 Python 子集。
- `--source-root` 指明 Python 包所在目录。例中 `src` 和 `--entry sensor.bridge` 对应 `src/sensor/bridge.py`。每个 `--module` 允许读取一个额外模块。入口和候选模块合计不超过八个。工具只追踪实际引用的路径，单次最多三份发布端源码，每份不超过 256 KiB。未授权的目标只显示导入断点。
- 可选 `--readback` 使用现有 monitor-readback/v1 文件。仅当工单与读回都确实使用同一系统时钟时指定 `--same-clock`。节点或设备不匹配拒绝输入，提交或版本声明冲突时停止发布端追踪。读回与录制时间不可比时保留标记。即使版本声明一致，也不能证明故障瞬间运行的配置。
- 核对静态订阅和发布话题的运行时重映射。该入口覆盖单个明确选定的 rclpy LaserScan 发布器、直接订阅回调、普通字典缓存、两参数纯转发函数、显式 from 导入及别名。支持的终点是原样返回 header.stamp，或按 header.frame_id 调用 setdefault 保存首个时间戳。动态插件、复杂分支、通用 Python 解释、C++ 和跨包运行时解析仍在范围外。结果只描述静态候选路径。

## 本机结果

固定同一份合成录制。连续两次接收时刻为 1680 和 1780 ms，帧戳同为 1410 ms。两条记录都由过期判定引用。判定时帧龄为 585 ms。工单阈值 500 ms，启动文件第 18 行将前方雷达阈值覆盖为 800 ms。复算从过期变为有效，不能据此判断输入时间已经修复。

| 工程输入 | 读取发布端源码 | 结果 | 建议 |
|---|---:|---|---|
| split-cache | 3/5 | bridge 第 15 行经 routing 转给 clock 第 2 行，按坐标系名保留首次时间 | 录制 /demo/raw_scan 与 /demo/scan，配对确认首次改写位置 |
| split-original | 3/5 | 只有 routing 第 1 行导入改变，改走 original 第 2 行，时间戳透传 | 优先查上游驱动和时钟 |
| split-cache 加示例读回 | 0/5 | 读回声明的提交与待查版本不同，时钟也不可比 | 先拿到故障时部署记录 |

上述三次是对同一工单的受控对照。发布端源码读取量不含预先解析的监控启动文件和参数文件。两版都有同名函数和缓存逻辑，全文命中无法确定调用关系。原有单文件索引均返回 unresolved_flow。未用这两个版本实际运行机器人。

## Agent 的贡献怎么判断

本地规划器按回执选择工具，最多 8 步、6 次工具调用。只接受带完整证据引用的补采建议。宿主从固定 Git 字节重新推导静态路径、检查部署冲突和最低证据集合，拒绝未经测量的根因声明。报告中的结构规则是复核条件，和规划器共享解析器，二者一致是验收要求，不是独立模型胜率。

现有样例说明解析导入关系可以消除同名代码干扰，确定性规则足以生成这里的补采建议。是否需要大模型应由独立工程的结果决定。优先收集一份现有解析器无法覆盖的真实工单，保留故障时部署版本、原始及转发帧和人工复核答案。比较直接规则和受限 Agent 的首个有效证据、错误归因、补采次数与工程师耗时。

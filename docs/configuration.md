# NT-011-B · 部署参数与停车事件的一致性核查

## 如何看一次调查

工程师拿到一份停车录制和一份部署参数快照。报告先定位速度变化，再回答两个问题。监测器报告的停车区域在这版配置里是否生效？当前这条扫描能否解释无效源停车？核查只读取本地文件。运行中修改过的参数、启动重映射和未录制的其他来源都需要单独复核。

| 清单 | 共用录制 | 预期结果 |
|---|---|---|
| [protection](../examples/configuration/protection.json) | N03 | FrontStop 已启用，动作是 stop。扫描新鲜且存在有效回波，符合保护停车 |
| [conflict](../examples/configuration/conflict.json) | N03 | 事件仍是 FrontStop，快照却禁用了该区域。保留变化边界，暂停归因 |
| [missing](../examples/configuration/missing.json) | N03 | 没有提供快照，申请补采事发参数 |
| [single](../examples/configuration/single.json) | A03 | front 超时覆盖节点值，585 ms 超过 500 ms，支持扫描过期 |
| [multiple](../examples/configuration/multiple.json) | A03 | 同一条扫描仍然过期，rear 也可能触发停车，保留边界并请求分源记录 |

~~~sh
uv run --locked nav2-triage configuration examples/configuration/single.json --json
uv run --locked nav2-triage report examples/configuration/multiple.json -o multiple.html
uv run --locked python -m evals --output runs/parameter-demo --followups
~~~

最后一条命令要求新目录。打开生成的 index.html。五项配置对照和三项追查共用原有案例，分别计分。通过表示符合预期的证据边界，样本量未增加。

## 同一录制对照两版配置

NT-015 的 `configuration-diff` 将清单所指快照作为 A，命令行明确选择的本地候选 YAML 作为 B。候选可来自另一个工程目录。两边沿用同一个完整节点名、清单声明、时钟、窗口和规则版本。一次读取 MCAP，按各自配置重新绑定输入指纹与证据引用。不会执行工程代码、加载启动文件、调用模型或改动现有配置。

```shell
nav2-triage configuration-diff examples/configuration/single.json examples/configuration/multiple.yaml --html sources.html --json
nav2-triage configuration-diff examples/configuration/protection.json examples/configuration/disabled.yaml --html zones.html
```

第一例的前方扫描年龄是 585 ms，阈值均为 500 ms。A 显式设置前方阈值，B 从节点继承，并启用了后方点云源。前方扫描仍过期，但无法排除另一来源。第二例的原停车区域被禁用，与录制中的保护事件冲突。两例都会写出报告并返回 1，提示需要复核。0 表示本次没有触发复核提示，2 表示输入或输出路径有误，3 表示处理或读写失败。已有 HTML 不会被覆盖。

报告对比受支持的规范化字段。L 表示 YAML 值所在行，继承项指向节点级设置，默认值没有行号。修改注释会改变文件摘要，但不会被计为配置差异。节点或必需参数缺失时不推断字段删除。不同配置的证据引用不可通用，候选引用只能在该版本的输入下核对。未知参数、区域几何形状、启动参数覆盖和运行时更新不在比较范围内。历史录制上的判断变化不能证明实际车辆行为发生变化，也不能用于批准放宽保护。

## 从工单追到 Git 提交

当两次提交都声称能解决停车问题时，先核对改动发生在驱动还是配置，再看实验测了哪一版。NT-015 的 `project-diff` 在工作站本地执行，需要 Git。仅选择自己信任的本地仓库。该命令不调用模型，不执行项目代码，不切换分支，不把工作区未提交的内容混入证据。

### 复跑两个候选方案

以下命令从项目根目录运行。第一条在全新目录创建独立的合成示例 Git 仓库，包含三个对照分支、一个启动覆盖分支和一个双源分支。其余命令只读这个仓库。示例生成器要求 Git 2.28 或更高版本。

~~~sh
python scripts/make_project_example.py runs/project-01
nav2-triage project-diff examples/configuration/single.json runs/project-01 --base recorded --candidate fixed --config config/monitor.yaml --source src/scan_adapter.py --html runs/fixed.html --json > runs/fixed.json
nav2-triage project-diff examples/configuration/single.json runs/project-01 --base recorded --candidate relaxed --config config/monitor.yaml --source src/scan_adapter.py --html runs/relaxed.html --json > runs/relaxed.json
~~~

使用 Bash 或 PowerShell 7.4 及以上版本进行 UTF-8 输出重定向。选择新的文件名，Shell 重定向会覆盖已有 JSON。HTML 由命令负责创建，已有文件会被保留。两个示例都返回 1，表示有变更需要人工复核。0 表示所选文件一致且没有配置复核提示，2 表示输入或 Git 读取被拒绝，3 表示处理或文件读写错误。

| 候选 | 看哪些证据 | 可以下的结论 |
|---|---|---|
| fixed | 扫描适配器删除首帧时间缓存，逐帧返回采集时间。YAML 未变 | 历史录制仍然是 585 ms 超过 500 ms。需要单独验证新版代码运行时的表现 |
| relaxed | 适配器未变。YAML 第 13 行将阈值从 500 ms 改成 800 ms | 同一条扫描被重新判作新鲜，报告标记 `longer_scan_timeout`。不能据此确认时间戳故障得到修复 |

若已有 [扫描适配器实验](jazzy-bench.md#扫描适配器修复验证)，可在重读实验记录的同时核对源码摘要。下例中的目录指该实验的完整输出。

~~~sh
python scripts/run_jazzy.py --adapter-repair --verify runs/repair-01 --project-report runs/fixed.json
~~~

必须恰有一个源码文件按旧版、新版的顺序同时匹配两份 SHA-256。改用 `relaxed.json` 会被拒绝。核对范围限于报告声明的源码摘要和该实验的录制与回执，不能证明报告的签发者、整套配置、工单输入与实验输入相同或代码已部署。只读复核不会运行 Git 工程中的代码。

### 接入已有工程

- 使用含 `.git` 目录的本地工程根目录。版本可选 HEAD、本地分支名、`refs/tags/名称` 或完整提交 ID。报告固定解析后的提交 ID。复跑优先用完整 ID。基线 YAML 必须与清单中的工单快照逐字节一致，连换行符也要核对。若拿到的是运行时导出的不同快照，先用 `configuration-diff` 核对差异。
- 两版配置使用同一仓库相对路径。按需重复传入 `--source` 指定最多八个源码文件。使用正斜线，支持 Python、C/C++、Rust 和 XML 的常用后缀。仅支持普通文件，单文件最多 256 KiB，源码必须为 UTF-8，至多 4000 行，每行至多 2000 字符。单文件最多显示 160 条增删行，超限时拒绝生成结果。重命名请分别指明旧路径和新路径。
- 源码只展示变更行。时间戳、超时、选中来源和停车区标注属于文本匹配，可能命中注释，也可能漏掉别名。判断依据仍来自 MCAP 与配置核查。未解析 launch 重映射、参数覆盖顺序和运行时更新。
- [JSON 契约](../contracts/v1/project-diff.schema.json)含提交 ID、相对路径、源码片段、配置和工单信息。HTML 与 JSON 都应留在本地，分享前检查内容。没有指定源码时只对照配置。

## 从启动文件追到参数来源

当工单显示前雷达阈值为 500 ms，但工程师在启动文件中看到 800 ms 时，先核对两处改的是哪个键。节点级 `source_timeout` 是默认值。前雷达显式设置了 `front.source_timeout` 时，修改节点默认值不会替换这个独立的键。对完全相同的节点和键，按启动声明的参数列表顺序取最后一次赋值。依据见 [Jazzy Node 参数顺序和命名空间](https://github.com/ros2/launch_ros/blob/jazzy/launch_ros/launch_ros/actions/node.py#L139-L166)。

在源码根目录运行下面三条命令。用新建的示例仓库，旧版示例没有 `overrides` 分支。分析只依赖本地 Git 与项目 Python 环境。

~~~sh
python scripts/make_project_example.py runs/launch-01
nav2-triage launch-trace examples/configuration/single.json runs/launch-01 --revision overrides --launch launch/monitor.launch.xml --html runs/node.html
nav2-triage launch-trace examples/configuration/single.json runs/launch-01 --revision overrides --launch launch/monitor.launch.py --share demo_bringup=. --html runs/front.html
~~~

| 场景 | 节点默认值 | 前雷达值 | 对同一条 585 ms 扫描的解释 |
|---|---|---|---|
| [XML 覆盖节点默认值](../examples/configuration/launch/monitor.launch.xml) | 1000 → 650 → 800 ms | 500 ms | 仍过期。前雷达保留基础 YAML 第 13 行的显式值 |
| [Python 覆盖前雷达](../examples/configuration/launch/monitor.launch.py) | 1000 → 650 ms | 500 → 800 ms | 重算为新鲜。需要复核超时阈值是否被放宽 |

这两组推算值已用隔离的 Jazzy Collision Monitor 完成配置后读回核对。测试未激活运动控制。工具本身只做静态分析。两例均返回 1，表示需要人工复核。覆盖记录中的删除线表示之前的赋值。来源链按加载顺序列出仓库路径、行号和原始值。A 是工单提供的快照，B 是启动声明在支持范围内的推算结果。B 的摘要绑定提交、启动文件、目标节点和有序输入层。快照与推算一致也不能证明运行中的节点未被改参。

**输入范围**

- `--revision` 默认 HEAD。先固定提交，再从该提交读取启动文件和引用的 YAML。按清单绑定的完整节点名选择唯一的 `nav2_collision_monitor/collision_monitor`。其他命名空间的同名节点不会参与合并。没有匹配节点的 YAML 会列为跳过。
- XML 支持直接的 `node` 与 `param`、`$(dirname)`、`$(find-pkg-share 包名)`。Python 只识别受限的静态语法，包括标准导入、单次赋值、`LaunchDescription` 中的 `Node` 列表、字面量参数字典和示例中的 `os.path.join` 路径。可重复使用 `--share 包名=仓库相对目录`，点号表示仓库根。映射由操作者提供，需核对安装目录与源码的关系。
- 不执行工程代码。涉及条件、动态替换、include、重映射、通配节点或无法确定的参数时拒绝推算。内联参数需要显式命名空间。最多 32 层、8 份 YAML、4096 次展开后的赋值。仅解释已有 Jazzy 监测参数子集。
- `--json` 输出 [launch-trace/v1](../contracts/v1/launch-trace.schema.json)。0 表示支持字段未触发复核，1 表示存在配置差异、覆盖冲突、跳过层或原有复核提示，2 表示输入无效或超出解析范围，3 表示处理失败。若需确认现场实际值，应保留节点版本、采集时间和运行时参数快照。

## 对照运行时读数

同一 Git 提交可以包含多个启动入口。工程版本相同，节点参数仍可能不同。先用上节生成的 `runs/launch-01` 和两份实测样例复核，无需在分析机上安装 ROS。

~~~sh
nav2-triage launch-trace examples/configuration/single.json runs/launch-01 --revision overrides --launch launch/monitor.launch.xml --runtime examples/configuration/runtime/xml-readback.json --html runs/matching.html
nav2-triage launch-trace examples/configuration/single.json runs/launch-01 --revision overrides --launch launch/monitor.launch.xml --runtime examples/configuration/runtime/py-readback.json --html runs/cross.html
~~~

第一份报告中，XML 声明和节点读回的 19 个可比字段相符。第二份刻意用同一提交的 Python 入口读数检查 XML 声明，检出节点默认阈值和前后两个源的阈值共三处差异。前雷达 500 ms → 800 ms 触发放宽提示。后方源在本例中已禁用，仍展示差异。两份快照来自独立回环网络中的 Jazzy Collision Monitor，采集前完成配置，未激活运动控制。样例设备和版本均为实验声明。该交叉对照无法判定真实现场如何启动。

**采集新快照**

在已加载 ROS 2 Jazzy 环境的采集机上，确认目标节点和设备编号后运行以下命令。按需填写 `--software-version` 和 `--deployment-commit`，后者填写实际部署的启动工程完整提交 ID。未知就省略。

~~~sh
python3 edge/monitor_snapshot.py --node /demo/collision_monitor --device-id amr-01 --output monitor-readback.json
~~~

采集器只调用目标的 GetParameters 服务。先读源和区域列表，再按固定字段清单连续读两次。发现重名节点、两次不一致、超时或超限时停止。不会写参数、切换生命周期或发送速度指令。双读不能排除两次采样之间的短时变化。输出为不超过 64 KiB 的 [monitor-readback/v1](../contracts/v1/monitor-readback.schema.json)，已有文件不会被覆盖。分析时将该文件传给 `--runtime`，无需联网。

**如何看结论**

- 完整节点名和已知设备编号必须匹配。缺失参数不会用默认值填补。软件版本与工单声明比对，部署提交与启动文件所在的 Git 提交比对。两者只核查操作者声明，无法证明进程加载的二进制或启动入口。
- 快照记录采集机的 Unix 时间区间。默认时间不可比。只有确认采集机与 MCAP 共用系统时基时才加 `--same-clock`，仿真或未知时钟会被拒绝。采集区间完全落在事件窗口内也只代表读数的时间位置。
- 表格以启动声明和实测值比较差异。运行时读数不参与历史工单的诊断重算。完整 [runtime-review/v1](../contracts/v1/runtime-review.schema.json) 保留启动报告、规范化快照摘要、版本与时间核查。含设备、话题和版本信息，分享前需检查。
- 两个示例都返回 1，表示需复核。样例 MCAP 使用仿真时间，且未声明部署软件版本。0 表示所选字段及声明未触发复核，2 表示输入不适用，3 表示处理失败。退出码不能作为部署批准。

## 清单约定

将以下字段合入原有清单。保留已有录制、时间窗、时钟、话题和实际控制链。参数文件放在清单目录内，使用相对路径。选中的是完整节点名，区分命名空间，不能只按末段名称猜测。

~~~json
{
  "parameters": "monitor.yaml",
  "deployment": {
    "config_id": "robot-07-commissioning",
    "parameter_binding": {
      "schema_version": "nav2-jazzy/v1",
      "node": "/demo/collision_monitor"
    }
  }
}
~~~

示例 [monitor.yaml](../examples/configuration/monitor.yaml) 包含源级和节点级超时。支持单一 ROS 2 参数文档、完整节点路径或嵌套命名空间、嵌套参数或点分字段。相对话题按节点命名空间展开。建议提供事件时段已解析的有效配置，保留节点版本和获取时间。该模式只实现 Jazzy 的部分语义，版本由清单指定。快照中的字段显式存在只说明快照包含该值，无法推断最初是操作员写入还是中间件补全。

- 有绑定但未列出文件时报告缺证。引用了不存在的文件会触发文件错误。没有绑定的旧清单继续使用原有人工声明；仅有文件名时预检提示 `parameters_not_bound`。
- `source_timeout_ns` 和非空 `stop_polygons` 在绑定模式下作为人工核对值。两边不一致时不采用任一值做强归因。超时单位为秒，接受非负十进制数，最多九位小数，内部转为整数纳秒。零有独立语义。
- 指令输入按实际控制链中输出前一环节核对。还要核对输出与状态话题。只将唯一启用、类型为 scan、话题匹配的源关联到扫描。其他类型可作为竞争解释，当前不解码其原始数据。区域核查覆盖名称、启用状态、类型与动作，不重算障碍点是否落在几何区域内。
- 版本默认值和各源继承规则参照 [Jazzy 节点配置](https://github.com/ros-navigation/navigation2/blob/jazzy/nav2_collision_monitor/src/collision_monitor_node.cpp#L229-L269) 与 [Source 配置](https://github.com/ros-navigation/navigation2/blob/jazzy/nav2_collision_monitor/src/source.cpp#L58-L81)。[停车分支](https://github.com/ros-navigation/navigation2/blob/jazzy/nav2_collision_monitor/src/collision_monitor_node.cpp#L399-L413) 只把启用且超时非零的源纳入无效源停车候选。变换容差独立展示，不与扫描过期或录制对齐阈值混用。

## 运行与扩展边界

| 模块 | 职责 |
|---|---|
| application/parameter_input.py 与 adapters/recording/parameters.py | 应用层负责清单路径、256 KiB 上限与指纹。适配器检查 YAML 结构、选择节点并扁平化参数，拒绝标签、锚点、别名、通配节点、重复键和重复参数路径。限制 16 层、约 16K 个事件 |
| domain/parameters.py | 冻结的参数、来源、冲突和核查结果契约，最多 32 个源与 64 个区域 |
| diagnostics/jazzy.py | 解释当前版本的默认值、单位和继承。新增发行版时引入新版本标识和解释器，保留旧版语义 |
| diagnostics/configuration.py | 独立核对部署声明、已映射话题和监测事件。输出 consistent、missing、conflict 或 limited |
| application/tools.py 与 application/findings.py | 把核查摘要附到已有的观测检查。复用六次工具预算，报告发布前重放所用检查。云端新增字段仅包含状态码和源计数，文件内容、节点名、话题名和指纹留在本地 |
| interfaces/report/configuration.js | 显示来源、冲突与监测事件链接。浏览器不重新解释配置 |

`configuration` 命令输出遵循 [parameter-check.schema.json](../contracts/v1/parameter-check.schema.json)。退出码 0 表示本次配置核查一致，1 表示需要复核，2 表示输入错误，3 表示处理或 I/O 错误。配置一致不保证诊断成立，仍需阅读 decision 和时钟、运动、导航证据。

快照原始字节摘要、参数解释及清单与录制的基础指纹一起绑定到本次输入。修改快照后，旧的定位引用、归档拼接和外发确认均不能直接沿用。即便只调整注释也会产生新的输入身份。完整性校验不能证明提供的文件就是现场生效配置。报告含选定字段和话题信息，分享前需检查本地部署数据。

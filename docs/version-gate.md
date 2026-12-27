# NT-017-B · 用同一个停车案例检查后续版本

修复扫描帧时间戳后，后续重构可能再次引入误停。另一个风险是通过推算时间让过期扫描看起来足够新。这里把恢复通行、断流停车、过期停车和障碍物停车放在同一次判定中。两个采样点都要核对指令、帧龄和监控动作。

## 运行

在[已配置的隔离仿真工作站](jazzy-bench.md)和仓库根目录中执行。每次使用新的输出目录。独立演示使用公开合成输入，无需车、模型或审批。

```sh
python -m scripts.version_gate run examples/regression/bridge --demo --candidate relay_v2 --output runs/relay
python -m scripts.version_gate verify examples/regression/bridge --demo --candidate relay_v2 --recorded runs/relay
```

第一条启动 12 次仿真。第二条只读复核已有录制，不启动 ROS。将两条命令中的候选名和目录同时改为下表中的另一个版本即可比较。负例预期返回 1，不能把所有非零退出都视为成功检出。

| 已登记发布节点 | 本机实测符合项 | 应观察到的现象 |
| --- | --- | --- |
| [relay_v2](../examples/configuration/publisher/relay_v2.py) | 12/12 | 保留采集时间，正常放行且三类保护有效 |
| [freeze_v2](../examples/configuration/publisher/freeze_v2.py) | 6/12 | 复用首帧时间，恢复与正常供数均误停。障碍物场景停车原因变成 invalid source，未满足 Guard 断言 |
| [retime_v2](../examples/configuration/publisher/retime_v2.py) | 10/12 | 推算重复帧时间，两个过期场景仍放行。事件锚点第一帧龄从 585 ms 降至 285 ms，速度从 0 变为 0.2 m/s |

历史用例见 [NT-017-A](regression-case.md)。本次环境为 Jazzy、Nav2 1.3.14、Gazebo 8.16.0。每种时序均保留原故障对照，另外五项使用新候选。历史列来自已复核的用例录制，待测列来自新仿真。12 项中包括两项原故障复现。运行结果仅覆盖合成激光扫描和单刚体运动。

## 如何核对结果

1. 打开 `index.html` 查看历史与本轮帧龄、速度、实际监控状态和各组 MCAP。用 `candidate.diff` 比较历史修复版与新候选。
2. [request.json](../contracts/v1/version-comparison.schema.json) 固定用例、原始故障、历史修复、待测源码以及计划摘要。[gate.json](../contracts/v1/version-gate.schema.json) 记录逐项对照与仿真回执。需要追查停车原因时查看 `review.json` 中对应探针的 monitor 和输出。原始轨迹在 `captures/`。
3. CI 读取退出码和 `junit.xml`。0 表示通过，1 表示行为回归，2 表示准入或离线核验失败，3 表示执行阶段失败，4 表示未复现。只有 0 可以通过。运行中断、存在 `failure.json` 或缺少 `gate.json` 时不得使用局部结果。HTML 和 JUnit 仅作展示，复核从录制和轨迹重新计算。
4. 没有 ROS 的开发机可在源码仓库执行 `python -m pytest -q tests/integration/test_version_gate.py`。三份测试夹具只含合成录制、轨迹和机器可读证据。测试会重新核对三种判定并检查替换录制、输入、保护参数和二进制摘要等情况。

## 工程接入边界

工作区模式用 `--workspace <历史审核目录> --repository <原工程> --expected <审核摘要> --candidate-sha256 <新源码摘要>` 替换 `--demo`，输入用例也要换成同一审批生成的草案。历史审批只绑定历史源码。新摘要用于确认比对对象，不授予部署权限。

可同时提供 `--candidate-repo <本地仓库> --revision <提交或分支> --path <相对路径.py>`。工具只读该提交的单文件并核对字节，记录实际提交 ID。建议固定完整提交 ID，在复核时重复提供参数。未提交的工作区改动不参与。执行器只载入[本地预登记版本](../scripts/jazzy_bench/bridge_versions.py)，不会执行任意仓库代码。

门禁核对输入摘要、到达时序、扫描几何、监控参数、仿真版本和监控二进制。原故障对照保持严格的时间戳要求。待测节点输出的合法帧时间偏差计为行为回归。坏录制或证据不一致会阻断核验。摘要用于检查一致性，不能替代可信构建签名。结论不授权自动合并、修改保护阈值或实车部署。

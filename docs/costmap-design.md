# P3-C · 生成的实验能否识别正确修复？

**在 K7 上保留增强规则。** 同一个 [Nav2 故障](https://github.com/ros-navigation/navigation2/issues/6267)，四组检查方案先冻结，再用 [P3-B 的采集器](costmap-bench.md)重新编译四个发布器、独立启动 40 次。评分程序对各组选择的订阅顺序和消息窗口执行断言。早先归档和新采集的失败位置与计数一致。两批均来自同一个开发样本。

## 拒绝该实现的轮数

一次断言失败就拒绝该轮实现。正确修复应该 0 次被拒，其余三列期望都为 5 次。误拒正确修复的方案不计缺陷检出。还要求旧版提前订阅正常、迟到订阅失败，两种顺序都检查两路底图，迟到后检查两路增量。改尺寸恢复另记覆盖。

| 检查方案 | 旧版 | 正确修复 | 只修显示 | 始终全量 | 验收 |
| --- | ---: | ---: | ---: | ---: | --- |
| 上游增量测试检查项映射 | 0 | 0 | 0 | 5 | 漏检 |
| 增强规则 | 5 | 0 | 5 | 5 | 通过 |
| Flash 通用编程提示 | 5 | 5 | 5 | 5 | 误拒 |
| Flash 受限调查提示 | 5 | 5 | 5 | 5 | 误拒 |

**漏检原因。** 修复前的 [handleCostmapUpdateMsgs](https://github.com/ros-navigation/navigation2/blob/c92ea2fd9008f50c0ec8447610800214b2a0dafb/nav2_costmap_2d/test/integration/test_costmap_subscriber.cpp#L159-L191) 在 SetUp 中先建读者，[costmap_pub_test](https://github.com/ros-navigation/navigation2/blob/c92ea2fd9008f50c0ec8447610800214b2a0dafb/nav2_costmap_2d/test/integration/test_costmap_2d_publisher.cpp#L133-L178) 也在激活前创建订阅。第一行仅把前者对原始底图、增量及全图计数的检查缩减到一次单格更新。没有执行上游 GTest 整套测试，也没有覆盖它对多次更新后重建地图的检查。

**规则能做到什么。** 读取发布分支和端点定义。发现订阅数门控及持久历史，枚举先订阅与先发布两种顺序，按出现的发布通道构建底图、单格更新及改尺寸恢复断言。这是针对已知组件写的规则，依赖具体标识符，未证明可以泛化。

**模型失分的位置。** 两组只读取了端点定义。通用组两次都先订阅。调查组主动交换了订阅和首次发布顺序，却没有改动栅格。两组都至少有一次在初始窗口就要求增量，此时正确实现只产生底图。评分保留原方案，附上缺失对照、无改动就要求增量等复核提示，不补写检查。

## 比较边界

- [源材料](../evals/p3/publisher.txt)节选自[修复前实现](https://github.com/ros-navigation/navigation2/blob/c92ea2fd9008f50c0ec8447610800214b2a0dafb/nav2_costmap_2d/src/costmap_2d_publisher.cpp)，保留原 BSD 声明。设计端只向模型提供[改写症状](../evals/p3/tickets/k7.txt)、工具定义和所选节选。可读 5 段，最多取 3 段，4 步内结束，120 秒上限。云端输入不含版本号、修复、观测或评分。设计和评分使用独立命令，模型无目录或命令执行权限。
- 两组共用模型、Harness、工具与预算，只更改提示。通用提示不代表完整 IDE 编程 Agent。每组只跑一轮，未评估开源任意工程、自由代码生成或未见过的故障。早到与迟到两种操作已在指令空间中提供。
- 每组最多写 2 条指令序列，每条最多 16 步。`join` 与 `publish` 的顺序决定读取哪个观测。`edit` 触发单格变化，随后可用 `resize`。`expect_` 检查单条完整样本及载荷，`absent_` 检查通道无消息。仅执行所写检查，同一顺序的重复序列共用同轮观测。程序不生成任意 C++ 或直接操作 ROS，采集器统一执行全部受支持的刺激。编译失败、参考行为漂移或记录不完整会阻断比较。
- [冻结方案](../evals/p3/frozen/plans.json)包含取证引用、模型消耗和断言。[独立复跑](../evals/p3/repeat/trials.jsonl)使用 Ubuntu 24.04、Jazzy 和 Fast DDS。每组模型各 2 次请求，通用组输入 1582、输出 148 token，调查组输入 1614、输出 133 token。按仓库费率合计约 ¥0.008640。没有人工修改模型方案。未做工时或执行速度对比。

## 无网络复核

使用已配置的项目 Python 环境。首条命令从逐步回执复算冻结方案，无需 Key。第二条独立评分生成 HTML 和 JSON，输出目录必须新建。第三条重算并校验两份报告。

~~~sh
python -m scripts.costmap_design --verify --output evals/p3/frozen
python -m scripts.costmap_compare evals/p3/frozen/plans.json --bench evals/p3/repeat --output runs/k7-review
python -m scripts.costmap_compare evals/p3/frozen/plans.json --bench evals/p3/repeat --output runs/k7-review --verify --require enhanced
~~~

`--require` 用于指定必须通过的方案，缺失或未通过时返回非零。省略 `--bench` 使用原 P3-B 归档。省略 `--require` 时退出码只表示评分流程是否完成。报告绑定方案和采集清单摘要，回执不带第三方签名。

生成纯本地基线可用 `python -m scripts.costmap_design --output runs/k7-local`。只有显式使用 `--live` 和 `--preview` 展示的请求集合摘要才会启用收费调用，需要另行确认权限和预算。一次新批次最多 8 次请求，按仓库费率预留 ¥0.16384。请求集合摘要只用于内容一致性检查。

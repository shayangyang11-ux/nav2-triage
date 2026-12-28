# EA-018 · Nav2 历史修复定位

给工程师一个能回查的代码位置和一项值得做的核查。问题限定为已知涉及 Navigation2 碰撞监控包的历史症状。这个评测不读取工单、不执行上游工程、不改参数。位置得分不能证明实车根因。

## 一次实验的结果

固定三份修复前快照。每例选两个文件，提交一个位置。下表是 dev64 的单轮结果。邻近指同文件内距离目标不超过 3 行，包含精确命中。

| 方法 | 两文件含目标 | 目标行可见 | 最终文件正确 | 邻近 | 精确 |
|---|---:|---:|---:|---:|---:|
| 词项与比较符规则 | 3 | 3 | 2 | 1 | 1 |
| 模型选文件，再用规则定位 | 2 | 2 | 2 | 0 | 0 |
| 模型选文件，再由模型定位 | 2 | 2 | 2 | 2 | 0 |

同一组选定片段里，模型比词项排序多找对两处邻近位置。它也漏选了一例关键文件。精确行得分更低。三个案例有意挑选，症状由知道修复的评测者改写，历史代码可能在模型训练集中。只向预测方法隐藏答案。没有比较 EA-017 的 Python 公式分析器或通用 C++ 静态分析器，也没有测量人工排查时间。不能据此宣称 Agent 整体优于规则。

| 公开上游改动 | 修复前位置 | 模型结果 | 工程师应复核的内容 |
|---|---|---|---|
| [原地旋转的速度比较](https://github.com/ros-navigation/navigation2/commit/017de6c22471a77bd366817493597a37963a3c85) | [types.hpp 第 30–31 行](https://github.com/ros-navigation/navigation2/blob/42d0bbd026f84fb6447982f4448ea5c51f6fdebb/nav2_collision_monitor/include/nav2_collision_monitor/types.hpp#L30-L31) | 第 32 行，解释了遗漏角速度 | 比较原地旋转和直行的候选速度，再确认调用路径 |
| [检测点数阈值](https://github.com/ros-navigation/navigation2/commit/bd47a9415537c273be75c5fe7b105e59c354c429) | [collision_detector_node.cpp 第 317 行](https://github.com/ros-navigation/navigation2/blob/f3a041a7d7081ab35d6c4fcd208d0949829a77e1/nav2_collision_monitor/src/collision_detector_node.cpp#L317) | 选到 polygon.cpp 第 312 行，提出旧参数覆盖 | 实际阈值为 4 且严格大于，与阈值为 5 且大于等于，对整数点数表现相同。先读回阈值，再看发布路径 |
| [点云高度坐标系](https://github.com/ros-navigation/navigation2/commit/3fc1600c51469a1d9659f1fa29815fdad6084b8a) | [pointcloud.cpp 第 126 行](https://github.com/ros-navigation/navigation2/blob/94062abd3ade251fe61b69deec069336368773db/nav2_collision_monitor/src/pointcloud.cpp#L126)，纯插入以前一可执行行为锚点 | 第 129 行，识别了高度坐标系问题 | 模型的实验建议只改 TF。应同时反向调整点云的原始高度，保持基座系障碍物位置不变 |

评分后的算例是人工写出的算术对照，既不反馈给提案方，也不计入命中率。没有回放真实停车事件。工程建议是保留规则候选并列展示互相冲突的位置，要求工程师核对运行证据。当前不让模型单独决定删除候选或下发改动。

## 在仓库根目录复跑

已有 Python 开发环境即可。首次准备公开文件需要访问 GitHub。清单取三次修复各自父提交下 nav2_collision_monitor 的 src 和 include 内全部 cpp 和 hpp，分别有 18、21、25 个文件，按 Git 对象去重后共 56 份。文件仍按[上游仓库许可](https://github.com/ros-navigation/navigation2/tree/94062abd3ade251fe61b69deec069336368773db/nav2_collision_monitor)管理，试用包只含清单。缓存下载失败可重新执行 fetch 补缺，已存在但损坏的对象会报错。后续操作用同一个缓存。

```powershell
python -m scripts.locate_nav2 --cache runs/ea018/cache --fetch
python -m scripts.locate_nav2 --cache runs/ea018/cache --output runs/ea018/rules
python -m scripts.locate_nav2 --cache runs/ea018/cache --output runs/ea018/rules --verify
```

每次生成使用新目录。打开 index.html 查看复核页，review.json 保留指标和原始位置。verify 要求逐字节相同。返回码 0 表示生成或复核成功，得分单独读取。

两种策略的第一步信息不同。规则索引全部生产文件，按英文分词、逆文档频率、邻近词和比较符排序。模型只看症状、包内相对路径和部分符号。第二步统一按文件切成 24 行块，在 25500 字节的片段预算内优先保留高分块，每次按文件交替取块。混合对照和模型看到相同片段。宿主绑定文件与可见行号，过滤空行等明显无效引用，不解析完整 C++ 语义。评分表锚点由人工依据上游差异固定。

### 模型回放

本轮 DeepSeek Flash 使用六次请求，仓库费率估算 0.046536 元。回执留在本机，公开代码库不携带运行记录。已有回执时可完全离线复核，不需要 Key。

```powershell
python -m scripts.locate_nav2 --cache runs/ea018/cache --record runs/ea018/flash --output runs/ea018/report
python -m scripts.locate_nav2 --cache runs/ea018/cache --record runs/ea018/flash --output runs/ea018/report --verify
```

回放会核对输入、请求摘要、可见行、步骤、用量和汇总文件。不能防止整组伪造，不能替代服务商账单或独立复跑。新一轮付费调用需另行授权。预览不联网。

```powershell
python -m scripts.locate_nav2 --cache runs/ea018/cache --preview
python -m scripts.locate_nav2 --cache runs/ea018/cache --live "获批的预览摘要" --output runs/ea018/new-flash
```

云端只允许固定来源与症状。预览摘要覆盖所有可能选出的两文件组合及请求正文。每例最多两次调用，合计预留 0.270336 元。无重试，拒答、服务失败、用量缺失或超限会停止。无效选择结束本例。未完成的案例按未命中保留，模型解释和建议以普通文本显示。

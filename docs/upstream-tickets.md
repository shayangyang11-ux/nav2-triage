# P2-D · 从 Nav2 速度异常工单复核代码定位

四份新增公开工单都有配置或复现信息，并能对应到已合并的改动。本轮复用 [P2-C](agent-value.md) 的定位策略和证据预算。另有一份关闭但未确认修复的工单，仅登记证据缺口。

## 样本与评分依据

| 上游工单 | 复现条件 | 合并改动 | 修复前评分行 |
| --- | --- | --- | --- |
| [#3481 超时立即归零](https://github.com/ros-navigation/navigation2/issues/3481) | 20 Hz 开环，超时 0.5 s，报告人提供实机配置与图 | [#3512](https://github.com/ros-navigation/navigation2/pull/3512) | 221–223、225–226，超时分支 |
| [#3526 倒车约束颠倒](https://github.com/ros-navigation/navigation2/issues/3526) | 加减速度幅值不同，关闭速度比例缩放 | [#3529](https://github.com/ros-navigation/navigation2/pull/3529) | 205–206，直接约束路径 |
| [#3699 起步卡在零速](https://github.com/ros-navigation/navigation2/issues/3699) | Humble，死区 0.25，输入 0.5，报告人给出版本对照 | [#3690](https://github.com/ros-navigation/navigation2/pull/3690) | 314，保存上一次速度 |
| [#5857 多帧同一时间戳](https://github.com/ros-navigation/navigation2/issues/5857) | Jazzy，带时间戳的指令，输出频率高于输入 | [#5858](https://github.com/ros-navigation/navigation2/pull/5858) | 313，复制消息头 |
| [#4863 多机时差警告](https://github.com/ros-navigation/navigation2/issues/4863) | 两台机器、扫描输入告警和参数清单 | 未核实修复 | 排除，不根据警告反推根因 |

每个快照固定到相应合并提交的第一父版本，未假设与报告人的安装版本逐字相同。第 3526 例的补丁同时修改了两处限制逻辑。按工单的 `scale_velocities=false`，[调用方](https://github.com/ros-navigation/navigation2/blob/ff4fd54076c64f6782b821c60319686413f2551b/nav2_velocity_smoother/src/velocity_smoother.cpp#L249-L278) 跳过第一处，因而第 185–187 行不参与评分。第 5857 例按 Jazzy 分支评分，新参数默认为关闭，不能仅凭合并状态判断部署后行为已经改变。

每例给出七个候选文件，覆盖速度平滑器、控制器和里程计工具。选两个文件，宿主最多展示 25,500 字节预算的片段，每例只交一个位置。所有分析方法沿用此前策略。位置参照由了解补丁的人选取，评分时才使用。四例均涉及同一个实现文件，固定猜这个文件就能得到 4/4，不能用文件命中率证明泛化。

| 离线方法 | 文件正确 | 同文件前后 3 行以内 | 精确 |
| --- | ---: | ---: | ---: |
| 词项重合 | 2/4 | 0/4 | 0/4 |
| 增强规则 | 3/4 | 0/4 | 0/4 |
| 可提前搜全文的旧规则，单列参考 | 3/4 | 1/4 | 0/4 |

增强规则在死区案例提交第 310 行，距参照仅 4 行。旧规则提交第 311 行，刚好位于邻近范围内。需要检查实际代码才能解释这个差异。没有独立实车根因标签或计时记录，误归因率和人工耗时均留空。

## 原始附件复核

单独校验 [#5857 仿真输出](https://github.com/user-attachments/files/24548838/cmd_vel_input_sim.txt) 的 SHA-256，按文件顺序保留每帧，时间戳转换为整数纳秒。387 帧中有 175 个不同时间戳。386 对相邻消息中有 212 对时间戳相同，0 对时间倒退。同戳消息里只有第 156 和 157 帧这一对速度不同。两帧均标记为 119.559 秒，角速度 z 从约 0.037660 变到 0.031533 rad/s。

只按时间戳去重会丢失速度变化。附件只有输出，缺少同步的上游输入、接收时间和里程计，无法推断机器人是否实际停顿。附件内容不参与模型请求。

## 复跑

已有项目开发环境即可。首次下载只获取 16 个去重后的公开源码对象和一份文本附件，保留在本地缓存。没有拉取或执行上游工程。源码、原始附件、模型回执和报告均不随仓库分发。

```powershell
python -m scripts.review_tickets --cache runs/p2d/cache --fetch
python -m scripts.review_tickets --cache runs/p2d/cache --output runs/tickets
python -m scripts.review_tickets --cache runs/p2d/cache --output runs/tickets --verify
```

打开新输出目录的 `index.html` 查看工单、参照位置和提交位置。`tickets.json` 保存逐案偏差、片段摘要、同戳记录编号和排除依据。离线核验重新计算并逐字节比对，已有目录不会被覆盖。

可选的 `--preview` 单独显示模型请求范围、预算和本批摘要，不发起调用。只有在授权后才使用 `--live <本批摘要> --output <新回执目录>`。每例最多两次请求，仅包含改写症状、公开目录和上游修复前片段。用 `--record <已有回执目录>` 加入历史模型对照，生成和核验时提供相同参数。未提供回执时不计模型成绩。

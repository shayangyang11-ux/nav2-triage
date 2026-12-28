# EA-019 · 从停车证据到源码复核

要回答的问题是“机器人停车时，扫描数据为什么看起来已经过期，修改转发代码会不会削弱保护”。本轮用一张合成工单演示静态线索、部署冲突与隔离回归。工作台使用本地受限规划器和确定性核查，不调用云端模型。

## 交互演示

使用已构建的源码环境，或按[试用包说明](quickstart.md)安装当前 wheel。需要 Python 3.12 和本地 Git。Windows 双击根目录的 `start-investigation.cmd`，按终端提示打开回环地址并输入一次性码。首次启动创建 `runs/source-review`，已有的 engineering-demo 不会被覆盖。其他系统可运行以下命令。

```sh
python -m scripts.engineering_catalog --demo --output runs/source-review
NAV2_TRIAGE_ENGINEERING=runs/source-review/project.json nav2-triage serve --db runs/source-review/desk.sqlite --port 8766
```

打开 AMR-01 的「修复与回归」。

1. **先看事件。** 末帧距监控事件只有 15 ms，但六帧采集戳相同，帧龄已达 585 ms，超过阈值 500 ms。展开「核对帧戳、来源与调查记录」，点击帧号回到时间轴。若重复戳随到达间隔推进，事件模型的帧龄为 85 ms。这是反事实计算。
2. **核对候选。** 本地规划器检查事件、查找发布者、追踪赋值。所选 Git 提交的 scan_bridge.py 第 17 行复用首帧时间。未取得部署读回，尚不能证明故障时运行了这段代码。「带入人工复核」只预填建议和监控证据，复核人及处理意见仍需手工填写。草稿仅在当前页面内存中暂存，刷新会丢失。
3. **加入冲突读回。** 演示使用另一份已登记读回，保留同一录制和事件。提交号不同、时钟不可比，当前对照停止追踪，显示部署补采项。此开关只切换演示结果，不能替换真实读回。下方上游历史修复链接属于 [EA-018](upstream-location.md) 的独立参考，未进入本车判因逻辑，点击链接需联网。
4. **复核修复风险。** 返回工单证据，生成隔离补丁。检查三个版本各 12 项既有回归记录。relay_v2 全部通过，freeze_v2 有 6 项未通过，retime_v2 有 2 项未通过。在 retime_v2 勾选「只看未通过」，查看过期帧被重新标记后仍然通行的反例。合成演示不能批准试验。不会连接车辆、修改仓库或启动 Gazebo。

## 从空目录验收

在项目根目录使用开发环境执行。第一条命令要求目标尚不存在。它建立独立仓库和工单，重算既有回归档案，检查真实服务入口对冲突材料的拦截，再生成隔离候选并保存 rehearsal.json。第二条命令在同一目录重算工单与源码复核，检查既有补丁、目录摘要和回执，逐字节比较记录。两个命令都不提交审核。

```powershell
python -m scripts.rehearse_inquiry --output runs/ea019-trial
python -m scripts.rehearse_inquiry --output runs/ea019-trial --verify
```

新目录会分配新的工单与运行 ID，分别核验各自的回执。输入均来自受信任的本地目录，摘要校验不提供来源认证。验证失败时保留原目录，检查工单、Git 对象、项目配置与回归档案。重建时换新目录。

## 复核自己的工程

沿用[工程配置流程](engineering-workbench.md)，在受信任的 project.json 中添加 `"inquiry": {}` 开启只读预检。没有该字段的已有配置保留原有按需规划。路径和文件清单仅由工作站操作者提供，浏览器不能提交任意路径。建议将 revision 固定到完整提交号。

- **部署读回。** 将 `inquiry.readback` 设置为包含 `input_sha256`、`sample`、`same_clock` 的对象。输入摘要可从来源区复制，区别于 MCAP 摘要。sample 嵌入完整 [monitor-readback/v1](../contracts/v1/monitor-readback.schema.json) 对象，只有已确认共用系统时钟时才设 same_clock 为 true。变更配置后重启服务。读回按工单输入绑定，设备与节点也必须相符。提交或版本冲突阻止生成和批准。已有补丁与重算证据不同会显示历史标记并隔离门禁。缺失读回允许离线推演，不能证明实际部署。
- **跨文件追踪。** 若单文件分析找到唯一发布者但无法确定赋值，可在 inquiry 中加入 `"modules":{"root":"src","names":["sensor.bridge","sensor.routing","sensor.clock"]}`。第一个模块为入口，所有映射路径均须包含在 sources。沿 [EA-015](project-inquiry.md) 支持的静态调用跟踪最多三份模块，逐份核对同一提交与内容摘要。跨文件结果仅给出配对补采或检查上游的方向，不生成跨文件补丁。
- **作用范围。** 目前针对有监控快照的单源扫描过期工单和选定的 Python 发布器。调用路径、部署版本和现场时钟仍需实际证据。未验证实车效果、板端负载、独立团队使用成本或人工节时。

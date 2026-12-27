# NT-010 · 从实际部署确定停车边界

同样缺少平滑指令，可能是设备没有安装平滑器，也可能是录制漏掉了一个通道。请根据事发时的控制器配置和话题重映射填写 deployment.control_chain。平台不会根据缺失记录自行缩短链路。

## 运行示例

~~~sh
uv run --locked nav2-triage compatibility examples/chains/direct.json
uv run --locked nav2-triage report examples/chains/direct.json -o direct.html
uv run --locked nav2-triage report examples/chains/missing.json -o missing.html
uv run --locked nav2-triage report examples/chains/arbiter.json -o arbiter.html
~~~

| 清单 | 用户声明的部署 | 预期结果 |
|---|---|---|
| [direct](../examples/chains/direct.json) | 上游 → 最终输出 → 里程计 | 输出归零时监测器请求保护停车，边界 upstream_to_output |
| [missing](../examples/chains/missing.json) | 上游 → 平滑器 → 最终输出 → 里程计 | 同一份 direct.mcap 缺少已部署的平滑通道，要求补采，边界为空 |
| [arbiter](../examples/chains/arbiter.json) | 上游 → 平滑器 → 仲裁器 → 最终输出 → 里程计 | 平滑指令持续运动，仲裁器输出最先归零。仅定位 smoothed_to_arbiter，仍需排查仲裁输入与运行状态 |

示例由[合成脚本](../scripts/make_chain_examples.py)生成。报告顶部显示每个环节的状态，点击环节可定位停车起点或最后一条采样，点击缺失环节查看映射详情。没有实车可靠性或硬件故障结论。

## 清单约束

在 [manifest](../contracts/v1/manifest.schema.json) 的 deployment 中加入 control_chain 字段。例如没有平滑器且部署了指令仲裁器时，以下为部署片段。

~~~json
{
  "config_id": "robot-04-mux",
  "control_chain": ["upstream", "arbiter", "output", "odometry"]
}
~~~

- upstream 是上游指令。output 是最终输出指令。odometry 是运动反馈。三者均须出现在声明中。若只有单个命令话题，当前 D01 无法定位跨模块边界。
- upstream 与 output 之间允许零至两个环节。smoothed 和 arbiter 各至多出现一次，两者同时出现时按现场顺序填写。仲裁器只检查其选中输出，不能由此判断哪一路输入被选中。
- 在 topics 中将每个环节映射到真实话题，并按需填写 role_clocks。未部署的环节不能保留映射。已部署却未映射或漏录的环节仍保留缺口，禁止将同一指令冒充相邻两个环节。
- 默认顺序为 upstream、smoothed、output、odometry。省略 control_chain 的旧清单沿用此顺序。非默认链路要求 D01 1.2。部署、映射或录制内容变化时，必须新建调查。历史报告按原规则复核。
- 只有与最终输出相邻的变化才可与监测器停车请求关联。更早出现的速度分歧与监测器信号冲突时暂缓判断。尾部断流仅在下游指令仍有运动记录并随后停车时才可定位。

## 接入扩展边界

当前内置的 recording_adapter 为 ros2_mcap，清单省略时使用该值。[组合入口](../src/nav2_triage/bootstrap.py)显式注册读取器。[读取路由与工具绑定](../src/nav2_triage/application/extensions.py)按名字选择实现，未知名称直接报错。元数据检查与窗口读取使用同一选择。添加其他格式还需实现 RecordingReader、规范化证据与来源校验。

[领域目录](../src/nav2_triage/diagnostics/capabilities.py)声明工具、前置检查和能力要求。[设备档案](devices.md)与录制证据共同决定可用工具。绑定时检查工具名称与宿主实现一致，并将每次读操作限制在本次调查窗口。清单不执行 Python 代码。当前仅支持内置 Nav2 停车调查，其他领域仍需实现对应的判断与校验逻辑。

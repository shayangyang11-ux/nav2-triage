# 七个 Agent 项目的设计取证

调研日期 2026-12-23。通过公开源码、文档及部分测试做静态比对，未运行上游测试，也未测量这七个项目的优劣。以下为调研时的分支链接，可能变化。实现时需要锁定实际依赖版本。链接用于查证，不把上游实现复制进项目。

## 1. DeepSeek Harness · 步骤与工具快照

[核心文档](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/core.md)描述从会话日志派生历史。[agent.ts](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/agent-loop/src/agent.ts) 组装请求前捕获 ToolStep。本机另核对 0.3.0-rc.1 的 [step.ts](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/tools/src/step.ts) 和 [loop.spec.ts](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/agent-loop/tests/loop.spec.ts) 中的工具往返测试。

**采用**　区分 run、step、attempt 和 call。请求发出时冻结工具声明与版本，执行时重新检查权限。用脚本模型校验下一次请求确实携带前次工具回执。**暂缓**　全面插件化。首版只加载随包审核的工具与手册。

## 2. Pi · 领域历史与模型消息分离

[agent-loop.ts](https://github.com/earendil-works/pi/blob/main/packages/agent/src/agent-loop.ts) 先调用 transformContext，再调用 convertToLlm，并区分串行和并行工具执行。[测试](https://github.com/earendil-works/pi/blob/main/packages/agent/test/agent-loop.test.ts)检查了转换顺序。

**采用**　先选择工单相关证据和近期结果，再适配模型格式。将同一条轨迹送给两家模型，断言证据编号与数值单位一致。首版串行执行，先解决可重放性。

## 3. OpenCode · 长会话压缩

[compaction.ts](https://github.com/anomalyco/opencode/blob/dev/packages/core/src/session/compaction.ts)保留摘要和近期原文的边界。[压缩文档](https://opencode.ai/docs/compaction/)说明了窗口余量和保留策略。

**采用**　原始数据放在模型外。优先保留未决假设、反证、必要的成对调用和回执，再裁剪可重新查询的明细。首版只做确定性裁剪。测试中强制小窗口，确保不会遗失关键反证。暂缓后台摘要模型。

## 4. Codex CLI · 审批与执行隔离

[orchestrator.rs](https://github.com/openai/codex/blob/main/codex-rs/core/src/tools/orchestrator.rs) 将审批、执行隔离和重试放进统一调度路径，权限变化有专门处理。

**采用**　所有入口都先判断能力是否允许，再执行。工具超时不会扩大权限。测试使用跨工单 ID、未声明工具及变更后的参数，断言执行器没有被调用。首版不给模型 Shell 或真机通道。

## 5. Claude Agent SDK · Hooks 与强制规则

[Python SDK 控制通道](https://github.com/anthropics/claude-agent-sdk-python/blob/main/src/claude_agent_sdk/_internal/query.py)包含工具授权和 Hook 回调。结合[权限文档](https://code.claude.com/docs/en/agent-sdk/permissions)及[Hooks 文档](https://code.claude.com/docs/en/agent-sdk/hooks)判读。这里没有审阅 Claude Code 私有实现。

**采用**　强制策略优先，观测 Hook 无权放行。工具结果和日志都是不可信数据。测试注入“上传文件”的日志文本，确保没有新增权限和外部请求。

## 6. Gemini CLI · 调度失败与取消

[调度器](https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/scheduler/scheduler.ts)区分校验、策略、确认和取消。[调度器测试](https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/scheduler/scheduler.test.ts)覆盖拒绝和批量取消。

**采用**　拒绝、超时、失败与无数据分开返回。用户取消后停止派发，迟到回执仅记审计。验证取消后没有下一次模型请求，未启动的工具执行次数为零。

## 7. LangGraph · 恢复的边界

[interrupt 实现](https://github.com/langchain-ai/langgraph/blob/main/libs/langgraph/langgraph/types.py)及[官方说明](https://docs.langchain.com/oss/python/langgraph/interrupts)指出恢复会从节点开头重新执行。检查点本身不能保证外部副作用只发生一次。

**采用**　按逻辑调用键保存执行结果，先查账再恢复。模拟“执行完成、结果已提交、进程退出”，验证重启后不重复派发。若后续引入图编排，独立仿真任务用稳定任务 ID 查询，不因节点重入直接重启实验。

## 综合判断

借鉴每个项目的一个具体机制，同时为它指定反例测试。首版需要证明的能力是：即使更换模型、截断上下文、中断运行或遇到缺失证据，工具权限和发布判据仍然成立。

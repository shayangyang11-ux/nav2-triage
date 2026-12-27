# NT-012-E · 离线交付与故障验收

本轮验收针对单机、单用户、脱机脚本策略和公开合成 MCAP。执行记录由已安装程序产生，固定规则与脚本策略沿用原评测集。这里没有验证真机成功率、人工节时或第三方模型表现。

## 交付形态

- Windows x64 免安装包包含隔离的 CPython 3.12、锁定依赖、工作台静态文件、两版样例和故障脚本。解压后运行 `start-demo.cmd`，首次创建两版工单并停在 V2 待复核。关闭后重新启动会保留已有进度。
- 轻量试用包可直接打开 `demo/index.html`。交互工作台需要先按包内 START-HERE.md 安装 wheel。使用已有环境的源码工作区可直接执行下方命令。
- 演示默认使用 8766 端口。日常工作区默认使用 8765。数据库和对应的 .assets 必须成套保留。演示脚本拒绝覆盖已有目录，故障脚本只在独立临时目录中模拟异常退出和资料丢失。

~~~sh
python -I -B -X utf8 scripts/workbench_demo.py --output runs/demo-amr --serve --port 8766
python -I -B -X utf8 scripts/accept_workbench.py --output runs/acceptance-01
~~~

在已安装环境中运行。Windows 免安装包可将 python 换成 `runtime\python.exe`。重复验收选用新的输出目录。输出报告以 `passed` 和进程退出码共同判定，耗时用于复查执行情况。故障演练只访问回环地址，使用随机端口。一次性凭据只经进程管道交换。外部模型、仓库路径和用户凭据不进入报告。

## 可复核的验收条件

| 场景 | 注入条件 | 成功标准 |
|---|---|---|
| capture_review | 导入含导航状态的合成 ZIP，模拟独立运动对照 | 核对 78 条消息、2100 ms 里程计证据、控制链边界和原包回读。[现场验收](site-acceptance.md)排除合成样例 |
| v2_rollback、v3_rollback | 创建带历史调查的旧结构工单，升级到 v4。将升级备份及匹配资料复制到另一个路径 | 结构版本还原，SQLite 完整性与外键检查通过，工单、原始输入和回放结果相同 |
| restart_and_sse | 在旧扫描样例读完第 2 条事件后断开 SSE。服务提交首条工具意图后由测试进程异常退出 | 重启显示中断。重复恢复只产生一次新作业。复用原运行和预算，按 Last-Event-ID 接续，拼接后与最终快照逐事件相等 |
| restart_at_limit | 对需用满六次检查的 TF 样例注入相同故障 | 重派占用工具预算，返回 tool_limit，保留历史，禁止发布判断。可显式重新调查 |
| handoff_and_restore | 两版交接后暂时移走 V1 录制，再用等长但不同内容的文件替代，最后恢复原件 | 回查和对照拒绝异常资料，V2 可独立核验。恢复后对照内容相同。重复结案无副作用，过期版本被拒绝，重启仍可追溯并重开 |

v3 演练用已知建表语句构造旧结构。回退检查使用当前版本的兼容读取器，不覆盖原库，也不把升级后的新增记录反向写进旧库。演练中的资料异常只修改合成副本。验收报告中的随机运行编号标识当次演练，临时库在结束时清理。若需保留可操作工单，使用独立演示入口。

## 构建与复查

先按[工作台说明](workbench.md)生成静态文件并构建 wheel。执行 `python scripts/build_preview.py` 后，轻量包内的 `demo/validation/acceptance.json` 来自临时环境安装的 wheel。Windows x64 可使用干净的独立 CPython 3.12 发行目录构建免安装包，构建解释器的 sys.base_prefix 应指向该目录。

~~~sh
python scripts/build_portable.py --python-home <standalone-python-directory>
~~~

构建器只从指定的干净发行目录复制标准库和所需二进制文件，依赖来自本次临时环境。构建端须提前备齐锁定依赖及 web/node_modules。免安装包解压后在受限 PATH 下运行相同验收，用包内解释器和合成样例重新创建数据库。所有检查通过后写入 `validation/acceptance.json`，校验归档文件清单及摘要，再发布到本地 dist。运行时依赖清单见 components.json。浏览器流程由 tests/browser/workbench.cjs 独立验证，可用 WORKBENCH_PYTHON 指向解压后的解释器。

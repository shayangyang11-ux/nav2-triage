# NT-012-A · 工单与资料版本

**NT-012-A**　单机 CLI。工单可以收纳多份录制、同一录制的配置更正和不同次实验。运行记录继续由既有离线 Archive 管理。CLI 通过显式关联把运行放入工单。NT-012-B 增加了[服务端调度与订阅](service.md)。

## 复现一张工单

在源码根目录执行下列命令，输出目录须为新目录。若使用试用包，先按 START-HERE.md 安装 wheel，将命令中的 `--locked` 换成 `--no-sync`。

~~~sh
uv run --locked python scripts/demo_case.py --output runs/case-demo
uv run --locked nav2-triage case list --db runs/case-demo/workbench.sqlite
~~~

打开输出目录里的 `case.json`、`v1.html` 和 `v2.html`。脚本通过多个独立进程创建工单、调查、关联、追加、校验和回放。它只用两份随仓库提供的合成录制。V1 的 followup-A05 有 77 条证据，V2 的 TF-covered 有 81 条。监测事件前的日志仍未证明节点内的查询结果。补充变换资料后，下一步可集中核实接收顺序、缓存和查询返回值。

这张单有两个资料版本，工单 version 为 3。第一次建单计 1，补挂首次调查再加 1，追加 V2 并同时关联第二次调查再加 1。每次执行的 ID 都会改变。

## 日常命令

以下为 PowerShell 示例，在仓库根目录选择一个新的数据库文件。调查与工单共用这个库。跨进程继续操作时可通过 `case list` 找回 case_id，再用 `case show` 获取最新 version。

~~~powershell
$db = "amr.sqlite"
$case = uv run --locked nav2-triage case create examples/investigation/tf.json --db $db --title "AMR-01 stop" --json | ConvertFrom-Json
$id = $case.case_id
$run = uv run --locked nav2-triage investigate examples/investigation/tf.json --db $db --json | ConvertFrom-Json
$prior = $run.trace.run_id
$case = uv run --locked nav2-triage case link $id $prior --db $db --revision 1 --version $case.version --json | ConvertFrom-Json
$next = uv run --locked nav2-triage investigate examples/transforms/covered.json --db $db --json | ConvertFrom-Json
uv run --locked nav2-triage case append $id examples/transforms/covered.json --db $db --version $case.version --relation supplement --reason "Same synthetic event with TF and deployment snapshot" --source-run-id $prior --run-id $next.trace.run_id
uv run --locked nav2-triage case show $id --db $db
uv run --locked nav2-triage case verify $id --db $db
uv run --locked nav2-triage case report $id $prior --db $db -o prior.html
uv run --locked nav2-triage case export $id --revision 2 --db $db -o recovered
~~~

| 选项 | 语义 |
|---|---|
| --version | 必填的预期工单版本。追加和补挂运行前检查，过期返回 stale_case，请重新核对 |
| --revision | 从 1 起算的资料序号，仅在本工单有意义 |
| --relation supplement | 人工确认同一事件的补充资料。完整新清单独立预检，不自动拼接录制 |
| --relation correction | 同一录制更正清单或配置。录制摘要必须一致 |
| --relation reproduction | 另一次复现实验。设备标识变化时限用此关系，禁止据此认定两次事件属于同一时钟 |
| --source-run-id | 可选，指明上一版中触发本次追加的运行。必须已关联到直接父版本 |
| --run-id | 可选，建单或追加时同时挂入本版已有终态运行。后续也能用 case link 逐次补挂 |

命令均支持 `--json`。查看 [Case](../contracts/v1/case.schema.json)、[CaseList](../contracts/v1/cases.schema.json)、[Revision](../contracts/v1/revision.schema.json) 和 [Migration](../contracts/v1/migration.schema.json) 契约。show 读取数据库元数据。verify 重新检查全部文件摘要、预检和已关联运行。report 使用指定运行与本版受管资料重新生成交互报告，不重新请求模型。export 将原始清单字节另存为 manifest.json，保留录制与参数的相对引用，拒绝已有输出目录。

## 从旧版历史库迁移

停止写入旧库后执行。目标路径和同名工作区文件须不存在，父目录须已存在。普通 `investigate --db` 新建的独立历史库仍为 v1，已有 v2 库也可接受普通调查。对 v1 直接执行工单命令会返回 migration_required。

~~~sh
uv run --locked nav2-triage case migrate legacy.sqlite --db workbench.sqlite --json
uv run --locked nav2-triage history --db workbench.sqlite
~~~

迁移以只读事务取一致快照，检查原版表结构、完整性、外键、四张历史表的行数和逐条运行记录，再发布新库。源库留在原位。如需回退，仍可使用原库，迁移后的写入不会自动合并回去。旧库没有清单原件，迁移不会自动建单。重新选择原件，用 `case create` 搭配 `--run-id` 或以后用 `case link`。匹配依据为 incident_id、历史输入摘要和录制摘要，旧运行没有绑定过的参数原文无法凭历史摘要补证。未完成运行需先恢复或取消。同一运行只能属于一个资料版本。

## 文件与维护边界

- 以 `amr.sqlite` 为例，备份时停止写入，将数据库和相邻 `amr.sqlite.assets` 目录一起保存。同名 .writer 仅用于进程锁。新资料会复制清单、MCAP、可选参数文件。每版按整包内容寻址，不同包仍可能重复存储同一份录制。请为暂存和正式资料留出磁盘空间。
- 导入只读取显式清单及其包内相对引用，拒绝越界、链接、目录联接和文件名冲突。清单上限 64 KiB，参数文件上限 256 KiB。录制按块复制。请先停止采集，使用已封存的本地文件。partial 和 no_data 会保留在版本元数据中。
- 先在同卷暂存、预检并发布完整目录，再以短事务提交工单版本与关联。失败不发布半张工单。进程被强制结束时可能留下暂存或未引用目录，当前不自动删除。相同资料再次导入时可复核并复用已发布的完整目录。
- 应用只追加版本，不提供原件修改入口。磁盘文件仍可被有操作系统权限的用户修改。摘要用于发现不一致，无法替代签名或防篡改存储。发现 corrupt_material 时保留工单元数据，暂停回放并用可信备份恢复文件。
- 在[网页工作台](workbench.md)复核及对照资料。存在待补采清单时请在网页逐项登记。结案后须先记录重开理由，才能继续追加、关联或重跑。

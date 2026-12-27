# NT-012-B · 本地调查服务

**0.1.0.dev24**　FastAPI 和 Uvicorn 提供单用户本机 API。每个工作区有一个调查线程，独立实验台账最多允许一个活跃执行者。调查沿用脚本策略、工具授权、预算与检查点，不连接模型厂商或机器人。可通过 [浏览器工作台](workbench.md)或 CLI 导入资料。

## 实验接口

以 `/api/v1/cases/{case_id}/runs/{run_id}/experiments` 为根。沿用同源会话和写操作 CSRF 校验。工单、调查与实验必须匹配。服务端选定台账、模板和执行器。Agent 只读取摘要。批准表示本机会话操作员确认计划，未实现多人审批或签名认证。

| 请求 | 行为 |
|---|---|
| GET 根路径、GET /{id} | 查看所选调查的实验记录与只读工具摘要 |
| GET /preview?version=2&tick_ms=20 | 核对资料后返回计划和摘要，不会执行实验 |
| POST 根路径 | 需要 Idempotency-Key、If-Match 工单版本及 tick_ms、plan_sha256。重新校验后仅入队 |
| POST /{id}/run、resume、cancel、recover | 使用 X-Plan-SHA256 和 If-Match 实验事件数。过期请求返回 412。执行命令在独立请求线程等待结果，其他请求可并发查询或取消。断开页面不会撤销操作 |
| GET /{id}/plot、report | 返回核验后的 SVG 曲线和独立 HTML，未完成的实验没有图表 |

If-Match 使用带双引号的整数。若执行请求的响应丢失，请先读取状态。已开始执行的任务不会因重复请求再次执行。详见[实验工作台](experiments.md)。

## 启动一张演示工单

在源码根目录执行。示例数据库名须为新文件。使用试用包时先按 START-HERE.md 安装 wheel，并将下列命令中的 `--locked` 换为 `--no-sync`。

~~~sh
uv run --locked nav2-triage case create examples/investigation/tf.json --title "AMR-01 stop" --db service.sqlite
uv run --locked nav2-triage serve --db service.sqlite --upgrade
~~~

已有 v2 或 v3 工单可直接使用第二行。首次启动需显式传入 `--upgrade`，后续省略。保留终端，记下本次启动码。服务仅监听 `127.0.0.1:8765`，可用 `--port` 更换端口。打开同源首页可操作工单。服务退出时停止领取新任务，等待当前只读调查结束。

## 用 PowerShell 操作服务

另开终端。以下命令针对刚创建的单工单演示库。在已有工作区中先通过列表确认 case_id。启动码只使用一次，勿写入脚本、URL 或日志。会话仅在本次服务进程中有效。若关闭客户端丢失 Cookie，需重启服务取得新码。

~~~powershell
$origin = "http://127.0.0.1:8765"
$api = "$origin/api/v1"
$code = Read-Host "One-time code"
$ticket = Invoke-RestMethod "$api/session" -Method Post -SessionVariable localSession -Headers @{ Origin=$origin; Authorization="Bearer $code" }
Remove-Variable code
$cases = Invoke-RestMethod "$api/cases" -WebSession $localSession
$cases.cases | Format-Table case_id,title,version
$id = $cases.cases[0].case_id
$detail = Invoke-RestMethod "$api/cases/$id" -WebSession $localSession
$rev = $detail.current_revision_id
$headers = @{
    "Origin" = $origin
    "X-CSRF-Token" = $ticket.csrf_token
    "Idempotency-Key" = [guid]::NewGuid().ToString("N")
    "If-Match" = '"' + $detail.case.version + '"'
}
$job = Invoke-RestMethod "$api/revisions/$rev/runs" -Method Post -Headers $headers -WebSession $localSession -ContentType "application/json" -Body '{}'
do {
    Start-Sleep -Milliseconds 300
    $job = Invoke-RestMethod "$api/jobs/$($job.job_id)" -WebSession $localSession
    $job | Format-Table job_id,status,run_id,error_code
} while ($job.status -in @("queued","preflight","running"))
if ($job.run_id) {
    $run = Invoke-RestMethod "$api/runs/$($job.run_id)" -WebSession $localSession
    $run.events | Format-Table seq,step,kind,tool,code
    $run.decision
}
~~~

使用同一组请求头和参数重发启动命令，会返回同一个 job_id 和它的当前状态。同键改参会返回 409。需要重新调查时重新读取工单版本并生成新键。要看图表，在项目目录中使用同一数据库和已完成的运行生成离线报告。

~~~powershell
uv run --locked nav2-triage case report $id $job.run_id --db service.sqlite -o investigation.html
~~~

## API 契约

统一前缀 `/api/v1`。会话建立后可读取 `GET /api/v1/openapi.json`。写请求需要精确匹配的 Origin，业务命令还需要会话 Cookie、X-CSRF-Token 和 Idempotency-Key。启动与恢复必须带 If-Match，其值为带双引号的工单版本。命令体仅接收固定长度的小型请求，最大 16 KiB。服务不接收客户端指定的本机路径。

| 方法和路径 | 用途 |
|---|---|
| POST /session | 用 Authorization Bearer 加启动码换取 HttpOnly、SameSite=Strict 的本地会话与 CSRF 令牌 |
| GET /session、GET /health | 重新读取当前会话的 CSRF 令牌，检查执行线程 |
| GET /cases、GET /cases/{case_id} | 工单列表、当前版本、当前资料、最近作业和选中结果 |
| POST /revisions/{revision_id}/runs | 仅启动当前资料。可传 `{"limits":{"steps":8,"tools":6}}`。202 响应包含作业与 Location |
| GET /jobs、GET /jobs/{job_id} | 可按 case_id 过滤作业列表。建档前按 job_id 查询 |
| POST /jobs/{job_id}/cancel | 取消排队、预检、运行或中断中的最新尝试。无请求体。已完成时保留原终态 |
| POST /runs/{run_id}/resume | 仅恢复已中断的受管离线调查。无请求体。返回新 job_id，继续原 run_id |
| GET /runs/{run_id} | 同一读事务返回已提交步骤、限额、消耗、结果和序号 |
| GET /runs/{run_id}/events?after=0 | Server-Sent Events，按当前运行的 seq 增量回放 |

JSON 契约包含 [作业](../contracts/v1/job.schema.json)、[运行快照](../contracts/v1/run.schema.json)与[进度事件](../contracts/v1/progress.schema.json)。错误体含 code、message、request_id。401 表示会话失效，403 表示来源或令牌不匹配，409 表示状态或操作冲突，412 表示工单版本过期，422 表示命令格式不正确，503 表示暂时无法执行。

### 订阅与断开

1. 拿到 run_id 后读取一次运行快照，用返回的 seq 作为 after。若需要完整回放，传入 0。
2. 每个 progress 事件的 id 为当前运行的 seq，data 包含 run_id 和 event。重连优先读取 Last-Event-ID。客户端按运行与序号去重。心跳不占序号，不显示估算百分比。
3. 发现序号缺口、游标超前或收到 resync 时，关闭旧订阅，重新获取快照。服务在短事务内读取每批最多 32 个事件，等待期间释放数据库连接。
4. 收到 completed、failed、cancelled 后关闭订阅并重新取最终快照。追平终态返回 204。interrupted 是独立的控制通知，提示关闭订阅并查作业状态。仅断开浏览器连接不会取消调查。

### 存储与故障边界

- v1 历史库先按[工单说明](cases.md)复制升级为 v2。v2 或 v3 升级为 v4 时，在同卷创建并核验 `.v2.bak` 或 `.v3.bak` 数据库备份，再以事务补齐任务表及复核、交接记录。已有备份不会被覆盖。升级前停止其他写入。备份不包括录制，须保留配套的 .assets 目录。回退应在停止服务后用匹配旧版本的程序另建工作区并复制匹配的资料目录，之后的 v4 写入不会自动合并。
- 工单 version 记录资料、调查关联及人工决定的变化。复核和重开追加审计记录并递增版本。补采核对结果与资料版本同时提交。作业入队先预留运行 ID，首个检查点、工单关联、版本递增和运行绑定一起提交。完成、取消或失败与最后检查点同事务。当前结果从本版已完成的关联中选择，失败或取消不替换此前的成功结果。
- 一个工单最多有一个待执行或活动作业。不同工单按入队顺序串行执行。运行未结束时禁止追加资料、复核和结案。取消会封存最后的已提交前缀，已进入工具的只读计算可能继续到返回，迟到的回执不会覆盖终态。
- 进程异常退出后，未建档预检可以重做。绑定过运行的未完成作业标为 interrupted，必须显式恢复或取消。恢复检查资料摘要、工具、规则、策略和原始预算。若上次只写入调用意图，重派会另计工具预算。仅承诺一次逻辑入队与受控重派。
- .service 文件由 SQLite 排他事务持有。进程结束后锁自动释放，不需要手工删除。通过 CLI 建立的普通调查仍走独立 Archive 路径。服务管理的运行必须通过服务取消或恢复。当前未实现远程多用户、云端自动重试和无期限存储清理。

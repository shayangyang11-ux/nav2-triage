# NT-012-C / D · 浏览器调查与复核工作台

**开发包 0.1.0.dev24**　浏览器通过同源 FastAPI 访问本地工单和受管资料。前端使用 React、TypeScript、TanStack Query 和 ECharts。打包后的 wheel 包含静态资源，不需要单独部署 Node 服务。

## 从演示工单开始

在已安装的源码工作区或 Windows x64 免安装包中双击 `start-demo.cmd`。进入 AMR-01 工单，在「版本对照」回查 V1 的 1992 ms 节点日志与 V2 的 TF 变换，再到「人工复核」核对补采依据。演示与正式工作区分开，首次启动创建资料，之后保留复核记录。参阅[验收说明](acceptance.md)。

## 从空库到第一条证据

如果已经拿到采集端导出的 ZIP，可按[采集证据包导入](capture-import.md)操作。下面演示清单与录制分开提供的流程。

1. 已安装当前开发包的 Windows 工作区可以双击根目录的 `start-workbench.cmd`。其他平台执行 `nav2-triage serve --db workbench.sqlite`。新文件直接初始化为 v4，已有 v2 或 v3 库首次启动须显式追加 `--upgrade`，备份和迁移见[服务说明](service.md)。
2. 保留终端，打开 http://127.0.0.1:8765/ 并输入终端的 One-time code。启动码只能兑换一次。刷新页面复用本地会话。关闭服务后会话失效。端口被占用时使用 `--port 8766` 并打开相应地址。
3. 点击「新建工单」。先用 `examples/investigation/tf.json` 和同目录 `tf.mcap`，参数快照留空。也可以选 `examples/transforms/covered.json`、`motion.mcap` 与 `shift.yaml`。从「新建工单」确认会创建独立工单。演示补采时只先导入第一份。
4. 点击「上传并预检」，核对清单、设备和缺口，填写标题后确认建单。点击「开始调查」。展开调查步骤，可查执行顺序、工具名和已提交事件。断线期间调查继续执行，客户端按已提交的序号续传。
5. 在「证据时间轴」选择底盘输出轨道的 2000 ms 记录，查看话题、通道、物理序号、数值和完整证据 ID。再点选里程计的 2100 ms 记录，复制链接或刷新页面。两条记录分别对应指令归零和反馈静止，时间先后本身不足以认定根因。
6. 切到节点日志的 1992 ms 记录，点击「人工复核」，填写复核人，选择「接受边界并申请补采」。检查依据记录、理由和补采窗口，预览后确认提交。没有调查补采建议时，仍可提出带证据的异议、按范围结案或直接追加独立资料。

## 同一工单的第二版资料

1. 在「人工复核」点击「登记补采资料」，选取 `examples/transforms/covered.json`、同目录 `motion.mcap` 与 `shift.yaml`，完成预检。两份合成录制模拟同一次停车的补充材料，选择「同次事件补充」。真实独立实验应选「另一次复现实验」，每项记为无法比较。更正配置需保持录制摘要相同。
2. 填写登记人、追加理由与每项的覆盖依据。演示样例的五个话题都有记录，可逐项登记已覆盖。系统检查对应角色和话题有无原始记录。记录存在无法证明全程连续、窗口充足或节点接收成功。缺失与不可比也必须说明理由。
3. 确认追加后启动 V2 调查，打开「版本对照」。左列为来源调查，右列为新结果。V1 有 77 条记录，V2 有 81 条。点选日志、动态变换或底盘输出可回到对应调查。录制侧能重建 1985 ms 查询，仍需节点查询返回值和缓存证据。仅在同一录制、同一试验、角色及时间基准一致且事件窗口重叠时，可同步高亮同一时刻的代表采样。不会插值，也不会拼接录制。
4. 复核 V2，可按现有范围结案。原判断、未确认项和引用仍可回查。异议需提供证据，保留待复核状态。重开要求填写理由。工单中心可按设备、标题、编号和处置状态筛选。复核页显示历史意见，资料版本页显示交接记录。

复核人和登记人为本机声明，工作台不提供身份认证签名或防篡改存证。草稿只保留在当前页面，其他标签页写入会要求重新核对，离开或刷新会丢失未提交内容。资料清单可选填 `deployment.software_version` 表示部署软件版本，不提供时显示未声明。

## 本机边界

- 首页和编译后的静态资源可在本机登录前加载。工单、作业、录制与证据 API 均要求会话。写操作继续验证来源和 CSRF 令牌。链接只有本地标识，不带登录凭据。分享链接需要同一工作区及有效会话。
- 每次上传包含一份清单、一份录制，以及清单指定时的一份参数快照。总请求上限 1 GiB，包含 multipart 开销。单独清单上限 64 KiB，参数上限 256 KiB。保留原始清单中的包内相对路径，所选数据文件名必须匹配。请预留浏览器上传暂存、预检复制和受管副本的磁盘空间。更大的本地录制可通过 CLI 建单。
- 本机同时保留一份待确认预检，15 分钟后失效。再上传成功会替换此前的预检。确认、主动取消或服务正常停止会清理待确认文件。异常结束可能遗留临时文件。重复确认同一预检和标题会返回原工单。
- 列表展示最近 200 条记录，搜索与状态筛选作用于已加载记录。工单中的调查记录还包括已关联的 CLI 历史，运行记录页只列服务作业。最新服务任务与当前选中的历史结果可能不同。
- 选点和回查均基于实际采样。窗口内最多 10,000 条映射记录，按采集时间排序，支持事件窗口、历史窗口和单角色筛选。图表保留分桶的首末、极值及诊断标记。缺测和时间间隔过大的位置断线。阶梯线用于阅读，点击轨道选取邻近的可见采样。时钟不可比时关闭联动读数。纳秒用十进制字符串传输，显示位置按 BigInt 差值计算。
- 本阶段使用离线脚本策略，不连接设备和云端模型。浏览器刷新不能恢复被删除的资料。没有当前调查引用时不推断旧证据所属的运行。

## 源码构建

在项目根目录使用 Python 3.12、uv 和 Node.js 24。首次安装依赖可能需要网络。已安装的试用包无需重新构建前端。

~~~sh
uv sync --locked --python 3.12
npm --prefix web ci --ignore-scripts
uv run --locked python scripts/export_openapi.py
npm --prefix web run typegen
npm --prefix web run build
uv run --locked nav2-triage serve --db workbench.sqlite
~~~

静态资源输出到 `src/nav2_triage/interfaces/http/static`。生成类型位于 `web/src/shared/api.d.ts`。改动接口后重新导出、生成类型并构建。发布时先构建前端再执行 `uv build --wheel`。预览脚本检查 wheel 内是否包含首页。浏览器联调使用 `npm --prefix tests/browser ci --ignore-scripts` 和 `uv run --locked node tests/browser/workbench.cjs`，Windows 默认 Edge，其他平台默认 Chrome。

## 新增接口

| 路径 | 用途 |
|---|---|
| POST /api/v1/imports | 上传 manifest、recording 和可选 parameters，返回 import_id 与资料预检 |
| GET 或 DELETE /api/v1/imports/{id} | 读取或放弃当前预检 |
| POST /api/v1/cases | 提交 import_id、bundle_id、title，Idempotency-Key 采用本次 import_id |
| GET /api/v1/runs/{id}/timeline | 读取已完成调查的轨道、采样索引、建议和焦点。metric 支持 linear_x、linear_y、angular_z 与 steering，pixels 范围为 64 至 4096 |
| GET /api/v1/runs/{id}/evidence/{eid} | 核验受管资料与原始输入，从指定运行回查完整证据 |
| GET /api/v1/cases/{id}/findings/{run} | 核验该工单的已完成调查，返回证据锚点、补采建议和复核记录 |
| POST /api/v1/cases/{id}/reviews | 以 run_id、actor、reason、evidence_ids 提交 collect、dispute 或 close |
| POST /api/v1/cases/{id}/reopen | 提交运行、操作者及理由，重开已结案工单 |
| POST /api/v1/cases/{id}/revisions | 提交已预检资料、来源调查、关系、理由及逐项核对，使用 import_id 作为幂等键 |
| GET /api/v1/cases/{id}/compare?left=…&right=… | 对照两次已完成的运行，返回双侧证据和禁止联动的原因 |

复核、重开与追加均需会话、来源、CSRF 令牌、Idempotency-Key 和取自详情 ETag 的 If-Match。完全相同的重试不重复写入。键冲突返回 409，工单版本过期返回 412。

# EA-006 · 单文件部署与设备状态

设备管理员用本地策略确定允许订阅的话题。每次现场采集由操作员提交一份已审核的任务，采集结束后把封存数据交给 NT 工作台。工作站可读取各台设备的最近任务状态。查看状态不会触发采集。

## 构建和首次注册

在工作站源码根目录生成新文件。构建脚本只打包白名单内的端侧代码、许可证、版本信息和参考模型。现场策略、任务、账号、密钥和原始录制均不进入包。

```shell
uv run --locked python -m scripts.build_edge --output runs/release/edge.pyz
```

记录命令打印的 SHA-256。通过现有可信渠道把文件交给设备管理员，**执行前**用 `sha256sum edge.pyz` 和已知摘要核对。摘要不能代替发行者身份验证。目标设备需要 Linux、Python 3.10 或更高版本，以及与该 Python 匹配的 ROS 2、消息包和 MCAP 写入器。可以先在没有 ROS 的主机注册并跑合成自检。

使用设备上的普通账号，在该账号独占的本地 Linux 文件系统中操作。以下命令以已核对的 `amr-01` 和 Jazzy 为例。实际使用时应替换设备编号、发行版、策略和任务。策略的设备编号必须一致，允许列表中必须包含指定发行版。

```bash
python3 -I edge.pyz register --device amr-01 --distro jazzy --policy policy.json
SITE="$HOME/.local/share/nav2-triage"
python3 -I "$SITE/edge.pyz" probe
python3 -I "$SITE/edge.pyz" status
```

首次注册写入 `registration.json`、`policy.json`、`model.json`、`edge.pyz` 和用户服务模板。目录已存在时拒绝覆盖。可在子命令前指定 `--home DIR` 做隔离演练。用户服务模板和 SSH 查询使用默认目录。注册信息只代表本机配置，不证明硬件身份。后续运行核对包和策略摘要。升级请在另一目录验证新包，切换前停止采集并保留旧任务目录。

## 提交一次采集

沿用 [NT-013 任务生成流程](collector.md)，使用工作站生成的任务摘要。下例中的 `TASK_SHA` 由操作员从审核回执填写。可选的 `--window window.json` 与现有单段截取语义相同。

```bash
python3 -I "$SITE/edge.pyz" assign --task task.json --task-sha256 "$TASK_SHA"
```

输出的 `job` 为一次性任务实例 ID。将它赋给 `JOB`，选择下面一个入口启动。重复执行 assign 会批准新的独立实例。run 会再次核验任务、注册信息和窗口设置。同一注册目录同时只接受一轮采集。任务消耗后不会自动重试。设备没有匹配的发布者时仍由原 ROS 图检查拒绝录制。

### 前台运行

```bash
source /opt/ros/jazzy/setup.bash
export ROS_DOMAIN_ID=25
python3 -s "$SITE/edge.pyz" run "$JOB"
```

ROS 域必须与登记的策略一致。使用 Ctrl+C 请求停止，保留已经写入的消息。正常完成返回 0，部分留存返回 1，拒绝返回 2，其他失败返回 3。模型失败独立显示为降级，不改变规则采集的完成状态。

### 可选的 systemd 用户服务

仅在使用默认目录和标准 ROS 安装路径的 Linux 主机上使用。确认模板内容后在普通账号下执行。服务只运行指定任务，无开机启动和自动重启。

```bash
mkdir -p "$HOME/.config/systemd/user"
install -m 0600 "$SITE/nav2-edge@.service" "$HOME/.config/systemd/user/nav2-edge@.service"
systemctl --user daemon-reload
systemctl --user start "nav2-edge@$JOB.service"
journalctl --user -u "nav2-edge@$JOB.service"
systemctl --user stop "nav2-edge@$JOB.service"
```

提前停止可能产生非零退出码。先查 `jobs/<job>/outcome.json` 和 `capture/status.json`，区分部分封存与录制失败。进程突然消失且没有完成回执时，Linux 状态查询在确认独占锁已释放后显示 `interrupted`。不要重用旧实例或将中断记录当作完整采集。

## 状态与工单

在设备上用 `python3 -I "$SITE/edge.pyz" status` 查看本机最近启动的任务。登记后未启动时显示待命。工作站也能对多个本机目录生成页面。请选择新的输出目录。

```shell
uv run --locked python -m scripts.edge_fleet --local runs/site-a --local runs/site-b --output runs/status
```

跨机器查看需要已经授权的 SSH 别名、已验证的主机密钥和非交互登录。只使用你自己维护的登记文件。把下面两项摘要替换为首次注册核对过的 64 位小写十六进制值。

```json
{
  "schema_version": "edge-fleet/v1",
  "devices": [
    {
      "device_id": "amr-01",
      "alias": "robot-lab-01",
      "package_sha256": "<部署包摘要>",
      "policy_sha256": "<设备策略摘要>"
    }
  ]
}
```

```shell
uv run --locked python -m scripts.edge_fleet --registry fleet.json --output runs/remote-status --watch
```

打开输出目录的 `index.html`。最多登记 32 台，最多并行查询 4 台。客户端只发送固定的 status 命令，校验主机密钥，不转发代理或端口。连接失败、格式无效或登记不匹配时，本轮不会显示上次的成功数据。每轮结束后等 5 秒再查询，Ctrl+C 停止。页面保留最后的检查时间。一次性查询若存在未核对成功的设备返回 2。登记比对不提供远程硬件证明。

每轮的 `jobs/<job>/events.jsonl` 记录提交、启动与结束。操作系统强制中断时可能缺失结束事件。按 [EA-005 工作站导入](edge-device.md)使用该实例的 `task.json`、`capture/`、原始目标文件，以及设备回执中的 `edge_sha256`。工作站先核对归档与设备观测，再创建工单。完整原始录制、模型提示和停车原因属于不同证据层次。

## 验证范围

隔离测试沿用 [Jazzy 测试环境](edge-device.md)。在 exercise 命令末尾追加部署包的绝对路径即可验证独立安装。用另一份新测试目录和 exercise-stop 验证并发拒绝与主动停止。联调只在独立网络命名空间内发送合成传感器和零速度消息。

本轮验证了 WSL Ubuntu 24.04、ROS 2 Jazzy、前台进程及本地工单复核。用户服务模板通过静态检查，SSH 客户端用模拟响应测试。实际用户服务、跨机 SSH、Humble 和 ARM64 板卡仍需在目标环境验收。

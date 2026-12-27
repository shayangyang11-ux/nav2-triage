# Nav2 Triage · Windows 开发与仿真工作站

适用于 Windows 11 x64、WSL 2、Ubuntu 24.04 和 ROS 2 Jazzy。以下以本地固定磁盘 F 为例。使用日常开发所用的 Windows 账户。PowerShell 示例中涉及项目的命令均从仓库根目录运行。安装前先保存正在编辑的工作。

## 1. 选择安装位置

| 内容 | 建议位置 | 用途 |
|---|---|---|
| Ubuntu 24.04 虚拟硬盘 | `F:\WSL\Ubuntu-24.04` | Linux 的 `/opt/ros/jazzy`、系统库、用户主目录、Gazebo 模型和 Linux 构建目录 |
| Docker Desktop 程序 | `F:\DockerDesktop` | Windows 端应用、CLI、Compose 插件 |
| Docker 的 WSL 数据盘 | `F:\DockerData` | 镜像、容器可写层、Docker 管理的数据卷及默认构建缓存 |
| 实验输出 | `F:\Nav2Lab\runs` 或新 Ubuntu 的 `~/nav2-lab/runs` | MCAP、报告和实验文件 |
| Windows 工程与缓存 | 保持现有工程可用，在 F 盘安排后续大文件 | Windows 项目内的 `.venv`、`node_modules`、`runs` 仍随项目目录存放 |

WSL 2 将发行版的 Linux 文件系统放入独立虚拟硬盘。[微软的磁盘说明](https://learn.microsoft.com/windows/wsl/disk-space)介绍了位置和容量管理。使用 `/mnt/c` 和绑定挂载时，数据仍写回给定的 Windows 路径。Windows 临时文件、设置、更新和默认交换文件仍可能占用系统盘。不要手工剪切正在使用的 VHDX。

## 2. 安装 Ubuntu 并确认位置

在管理员 PowerShell 查看已有发行版。已经有 Ubuntu-24.04 时跳过安装，先确认位置。保留现有 Ubuntu 20.04 和 Noetic。

```powershell
wsl --list --verbose
New-Item -ItemType Directory -Force -Path F:\WSL | Out-Null
wsl --install -d Ubuntu-24.04 --location F:\WSL\Ubuntu-24.04
```

首次启动按提示建立普通 Linux 用户和密码。进入 Ubuntu 后输入 `exit` 返回 PowerShell。检查实际注册位置。

```powershell
Get-ChildItem 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss' |
  ForEach-Object { Get-ItemProperty -LiteralPath $_.PSPath } |
  Select-Object DistributionName, Version, BasePath
```

只在 `Ubuntu-24.04` 的 Version 为 2 且 BasePath 指向 F 盘时继续。若安装到了其他盘，先停止安装大型软件包。保存工作、备份确认后再使用 WSL 自带的迁移功能。不要注销旧发行版。参阅[微软 WSL 命令说明](https://learn.microsoft.com/zh-cn/windows/wsl/basic-commands)。

## 3. Ubuntu 内的软件清单

从项目根目录的 PowerShell 执行。脚本只支持 Ubuntu 24.04，使用 Ubuntu 自带的 Python 3.12。安装过程中会请求 sudo 密码，APT 给出最终依赖和空间估算后再确认。

```powershell
wsl -d Ubuntu-24.04 -- bash ./scripts/setup_jazzy.sh list-full
wsl -d Ubuntu-24.04 -- bash ./scripts/setup_jazzy.sh install-full
wsl -d Ubuntu-24.04 -- bash ./scripts/setup_jazzy.sh check-full
```

基础版仍可使用 `list`、`install`、`check`。完整模式可以在基础版上补装，两个模式使用相同的软件源和版本。若出现 ros-dev-tools 依赖冲突，先核对 [ROS 2 Jazzy 安装说明](https://docs.ros.org/en/jazzy/Installation/Ubuntu-Install-Debs.html)中 Ubuntu 软件源的 noble-updates 和 noble-backports 设置。

| 直接安装包 | 功能 |
|---|---|
| ros-jazzy-ros-base、ros-jazzy-desktop | ROS 2 Jazzy 基础和桌面套件 |
| ros-jazzy-navigation2、ros-jazzy-nav2-bringup、ros-jazzy-nav2-collision-monitor | Nav2、启动编排、碰撞监测 |
| ros-jazzy-ros-gz、ros-jazzy-gz-sim-vendor、ros-jazzy-ros-gz-sim、ros-jazzy-ros-gz-bridge | Gazebo Harmonic 和 ROS 桥接 |
| ros-jazzy-nav2-minimal-tb3-sim、ros-jazzy-slam-toolbox | 参考仿真场景和建图。参考模型不影响其他底盘接入 |
| ros-jazzy-robot-state-publisher、ros-jazzy-xacro | 机器人模型与坐标变换 |
| ros-jazzy-rviz2、ros-jazzy-rqt-graph、ros-jazzy-tf2-tools | 可视化、话题拓扑、TF 检查 |
| ros-jazzy-rosbag2、ros-jazzy-rosbag2-storage-mcap | 录制与回放 |
| ros-dev-tools、build-essential、cmake、git、python3-venv、python3-dev、gdb、ninja-build | colcon、rosdep、C++ 和 Python 构建调试 |

脚本另用 ca-certificates、curl、software-properties-common 和官方 ros2-apt-source 配置仓库。选用[官方 Jazzy 与 Harmonic 组合](https://gazebosim.org/docs/harmonic/ros_installation/)，不需要再加另一套 Gazebo 软件源。可查阅 [Nav2 快速开始](https://docs.nav2.org/jazzy/getting_started/quickstart/quickstart/)。完成后应看到 `Verified profile full` 和 `NT-014-C3 ENVIRONMENT PASS`。这仅确认环境可用性。每个新的 Ubuntu 终端运行 ROS 命令前执行 `source /opt/ros/jazzy/setup.bash`。普通 Python 项目依赖与 ROS 系统 Python 分开维护。

## 4. Docker Desktop

本仓库的 `compose.ros.yaml` 用于隔离检查 Humble 和 Jazzy。原生 ROS 仿真可单独使用。复现完整开发环境时建议准备 Docker Desktop 的 WSL 2 后端和 Linux 容器。不要在同一 WSL 发行版重复安装 Docker Engine。

从 [Docker Desktop Windows 安装页](https://docs.docker.com/desktop/setup/install/windows-install/)下载 x86_64 安装程序，保存到 F 盘。在安装程序所在目录打开管理员 PowerShell，以下命令仅用于全新安装。安装界面中的许可由使用者自行阅读和确认。

```powershell
Start-Process -FilePath '.\Docker Desktop Installer.exe' -Wait -ArgumentList 'install','--backend=wsl-2','--installation-dir=F:\DockerDesktop','--wsl-default-data-root=F:\DockerData'
```

已安装时，使用 Docker Desktop 的 **Settings → Resources → Advanced** 查看和更改磁盘映像位置。先确认数据盘在 F 盘，再拉镜像。需要从 Ubuntu 使用 Docker 时，在 **Resources → WSL Integration** 中明确打开 Ubuntu-24.04。默认发行版仍是 20.04 时可关闭默认集成，避免影响旧系统。参阅 [Docker WSL 2 文档](https://docs.docker.com/desktop/features/wsl/)。

启动 Docker Desktop 后打开新的 PowerShell，检查客户端、服务端、Compose 和配置。后两条命令从项目根目录运行。最后一条为可选预下载，会占用网络和镜像空间。

```powershell
docker version
docker compose version
docker info --format '{{.OSType}}'
docker compose -f compose.ros.yaml config --images
docker compose -f compose.ros.yaml pull
```

预期操作系统为 `linux`。两个 ROS 镜像由 Compose 管理，无需将 Humble 另外装入 Ubuntu 24.04。

## 5. Windows 和项目依赖

- Git、Windows 端 Node.js 24、npm、Edge、VS Code。推荐安装 VS Code 的 WSL 扩展。按需安装 Python、C/C++、CMake Tools 和 Container Tools 扩展。Windows 端无需再安装 Linux 的编译器。
- Python 3.12 与 uv 0.14.0 为当前 CI 基线。已有项目虚拟环境可以沿用。后端依赖、MCAP 解析、OpenTelemetry、格式化、类型检查、分层检查、pytest 由 pyproject.toml 与 uv.lock 管理。
- 前端 React、TypeScript、Vite、ECharts、TanStack Query 和图标由 web/package-lock.json 管理。浏览器测试依赖由 tests/browser/package-lock.json 管理，默认使用 Windows Edge。无需逐个全局安装。
- 仅在新工作区或需要重建依赖时执行下列命令。`npm ci` 会重建对应目录的 node_modules。先确认当前终端可以运行 uv，并且没有正在使用的开发服务。

```powershell
uv sync --locked --python 3.12
npm.cmd --prefix web ci --ignore-scripts
npm.cmd --prefix tests/browser ci --ignore-scripts
```

若要减少 Windows 缓存，可在启动开发命令前设置当前 PowerShell 会话的目录。已有虚拟环境和缓存不迁移。设置 UV_PYTHON_INSTALL_DIR 后，uv 新管理的解释器会进入新目录，可在下次重建环境时再设置。

```powershell
$env:UV_CACHE_DIR = 'F:\Nav2Lab\cache\uv'
$env:npm_config_cache = 'F:\Nav2Lab\cache\npm'
$env:UV_PYTHON_INSTALL_DIR = 'F:\Nav2Lab\python'
New-Item -ItemType Directory -Force -Path 'F:\Nav2Lab\runs' | Out-Null
```

项目输出使用显式目录，例如 `--output F:\Nav2Lab\runs\trial-001`。后续另选新目录。WSL 内的 Linux 工程建议放在 `~/nav2-lab`，避免和 Windows 共用虚拟环境、node_modules 和编译产物。

## 6. 当前无需额外安装

- 工单、追踪、实验账本沿用 SQLite。没有独立的数据库、Redis、向量数据库或消息队列安装要求。
- 默认调查和演示不需模型密钥、本地推理服务、CUDA 或 TensorRT。端侧 RKNN、相机、雷达与串口驱动按实际板卡和联调节点选择。
- 后续源码对照和修复建议先复用 Git 与当前开发栈。PostgreSQL、Go、Rust、分布式 Worker、MCP 或 GPU 仿真依实际需求再选。路线依据见 [roadmap.md](roadmap.md)。

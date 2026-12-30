# SyncPulse

开源的 Windows 桌面文件同步工具，支持**本机跨磁盘**、**Windows SMB 共享**与**局域网设备直连**同步。

## 核心特性

- **任意粒度同步 + 局部勾选**：支持整个磁盘（如 `D:\`）、任意目录或单个文件；选中磁盘或目录后可打开**懒加载勾选树**，只勾选要同步的子文件夹/文件，未勾选的内容不会被扫描、复制或镜像删除。
- **双模式局域网同步**：
  - **局域网设备直连**：两台电脑同时打开 SyncPulse，支持 UDP 自动发现与手动 IP/端口 + 配对码（PIN）认证，基于流式 HTTP `/api/v1` 传输。
  - **Windows 共享兼容**：可直接填写 `\\IP\共享名\路径`，无需对端安装软件。
- **首页多任务管理**：在首页创建、编辑、删除多个同步任务，并支持为单个任务开启定时自动同步。
- **可视化的差异对比与手动对齐**：
  - 一键选择：**仅备份（左 → 右，不删右侧 / 右 → 左，不删左侧）**、**镜像（以左边为准删右侧 / 以右边为准删左侧）**、**双向合并（保留较新，不删除）**、**全部跳过**。
  - 支持对**单个文件**改选操作方向，以及右键对**所在目录**批量指定以哪边为准。
- **安全删除策略**：默认移入回收站；UNC 网络路径或不支持回收站的卷会自动回退到 `.syncpulse_backup` 备份目录，也可选择永久删除。

## 界面预览

![SyncPulse 首页任务管理](docs/screenshots/01_home_tasks.png)

![SyncPulse 差异对比与手动选边工作台](docs/screenshots/03_diff_workbench.png)

更多截图：[新建/编辑任务](docs/screenshots/02_task_editor.png) · [磁盘/目录局部勾选树](docs/screenshots/05_selective_tree.png) · [位置变化确认弹窗](docs/screenshots/08_move_resolution.png) · [持久化同步记录](docs/screenshots/06_sync_records.png) · [记录文件级明细](docs/screenshots/07_record_detail.png) · [程序运行日志](docs/screenshots/09_runtime_log.png) · [局域网设备与配对码](docs/screenshots/04_lan_devices.png)

## 架构概览

```text
src/syncpulse/
├── core/      # 纯 Python 同步引擎（模型、扫描、端点抽象、差异引擎、执行器、调度器）
├── lan/       # 纯 Python 局域网服务与 UDP 自动发现（FastAPI + Uvicorn）
├── storage/   # 版本化 JSON 配置、任务与历史持久化
└── ui/        # PySide6 桌面界面（首页卡片、编辑器、差异工作台、远程浏览器）
```

详细文档与接手指南：
- [项目上下文与硬约束（接手必读）](PROJECT_CONTEXT.md)
- [开发记录与开发者接手指南](docs/DEV_LOG.md)
- [架构说明](docs/ARCHITECTURE.md)
- [局域网协议](docs/PROTOCOL.md)
- [设计决策 (ADR)](docs/DECISIONS.md)
- [路线图](docs/ROADMAP.md)
- [AI 与维护者上下文索引](AGENTS.md)

## 快速开始

### 方式一：一键双击启动（推荐）
直接双击项目根目录的 **`启动SyncPulse.bat`**（自动无黑窗启动桌面界面）。

### 方式二：命令行启动
需要 Python 3.12 与 [`uv`](https://docs.astral.sh/uv/)：

```powershell
# 安装依赖
uv sync

# 启动桌面应用
uv run syncpulse

# 无头自检
uv run python -m syncpulse --self-check
```

## 局域网配对使用

1. 在两台局域网电脑上分别打开 SyncPulse，确保防火墙允许 TCP `18765` 与 UDP `18766`（可在「设置」中自定义）。
2. 在「局域网设备」页查看对方电脑的 IP、端口与 6 位配对码（PIN）。
3. 在「新建/编辑任务」中选择「局域网设备直连」，下拉选择自动发现的设备或手动填写 IP/端口与配对码，点击「测试连接」后即可远程浏览磁盘/目录/文件。

## 打包 Windows `.exe`

```powershell
uv sync --extra build
powershell -ExecutionPolicy Bypass -File scripts/build_exe.ps1
```

## 测试与代码检查

```powershell
uv run ruff check src tests scripts
$env:QT_QPA_PLATFORM = "offscreen"
uv run pytest -v
```

## 参与贡献

请阅读 [CONTRIBUTING.md](CONTRIBUTING.md) 与 [AGENTS.md](AGENTS.md)。

## 开源协议

基于 [MIT License](LICENSE) 开源。

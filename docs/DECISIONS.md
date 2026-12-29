# Architecture Decision Records (ADR)

## ADR-001：采用 Python 3.12 + PySide6 + uv
- **背景**：目标机器已预装 `uv` 与 CPython 3.12，无 Node/Go/Rust/.NET SDK。
- **决策**：使用 `uv` 管理 Python 3.12 虚拟环境与依赖，桌面端采用 PySide6，支持直接运行与 PyInstaller 打包为 Windows `.exe`。
- **权衡**：启动与迭代速度极快，社区生态完善；缺点是打包体积较 Go/Rust 原生程序略大。

## ADR-002：局域网采用双模（FastAPI/HTTP 直连 + Windows SMB 兼容）
- **背景**：用户既需要稳定免共享权限的双端直连同步，也可能连接 NAS 或未安装本软件的 Windows 共享文件夹。
- **决策**：`LocalEndpoint` 直接支持本地盘/目录/文件及 SMB UNC 路径；`LanPeerEndpoint` + `LanServer` 基于 FastAPI + Uvicorn + httpx 提供流式 HTTP `/api/v1` 直连与 UDP 发现。
- **权衡**：无需自研脆弱的裸 TCP 协议，同时兼顾零配置局域网传输与 SMB 兼容性。

## ADR-003：`smart` 智能差异对比（大小 + 时间容差 + 按需 SHA-256）
- **背景**：大盘/大目录全量计算 SHA-256 耗时高；仅看大小和时间在 FAT32/跨系统下又容易误判。
- **决策**：默认采用 `smart` 模式（2s mtime 容差，仅在大小相同且时间差超过 2s 时按需拉取两端 SHA-256），同时保留 `hash` 与 `size_mtime` 模式供用户选择。

## ADR-004：安全删除默认移入回收站，不支持时自动回退备份目录
- **背景**：镜像覆盖可能误删重要文件，而 SMB UNC 路径或部分卷不支持 Windows 回收站。
- **决策**：默认 `trash`；遇到 UNC 路径或 `send2trash` 报错时，自动回退至 `<root>/.syncpulse_backup/<timestamp>/...` 并在结果中返回提示说明。

## ADR-005：面向开源与长期维护的上下文工程
- **背景**：项目计划长期开源迭代，需要同时对人类贡献者与 AI 协作友好。
- **决策**：严格隔离 `core/`、`lan/`、`storage/` 与 `ui/`；保留精简的 `AGENTS.md` 索引、`docs/` 设计文档与 `schema_version` 版本化存储，确保后续改动上下文成本可控。

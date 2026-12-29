# SyncPulse — AI & Maintainer Context Map

> 保持本文件精简（< 150 行）。当目录职责、不变量或常见扩展入口变化时，请同步更新本文件。

## 项目概览

SyncPulse (`v0.1.0`) 是一个基于 Python 3.12 + PySide6 的 Windows 开源桌面文件同步软件，支持本机跨盘、Windows SMB 共享 (`\\IP\Share`) 以及双端局域网直连（UDP 自动发现 + FastAPI 流式 HTTP `/api/v1`）。

## 目录与职责

| 路径 | 职责 |
|---|---|
| `src/syncpulse/__init__.py` | `APP_NAME`、`__version__` |
| `src/syncpulse/__main__.py` | CLI 入口（支持 `--version`、`--self-check`、默认启动 GUI） |
| `src/syncpulse/core/models.py` | Pydantic v2 模型、枚举、路径归一化校验 |
| `src/syncpulse/core/scanner.py` | 本地/SMB 盘、目录、单文件迭代扫描，忽略规则，SHA-256 |
| `src/syncpulse/core/endpoints.py` | `SyncEndpoint` 抽象、`LocalEndpoint`、`LanPeerEndpoint`、工厂 |
| `src/syncpulse/core/diff_engine.py` | 双端差异对比、策略套用、单文件/目录覆盖、计划汇总 |
| `src/syncpulse/core/executor.py` | 分阶段执行（先建目录、再流式复制、最后自底向上删除） |
| `src/syncpulse/core/scheduler.py` | 后台定时同步调度器（按任务间隔触发，防重入） |
| `src/syncpulse/lan/protocol.py` | `/api/v1` 协议常量与请求/响应模型 |
| `src/syncpulse/lan/server.py` | FastAPI + Uvicorn 后台服务（PIN 鉴权、流式上传/下载） |
| `src/syncpulse/lan/discovery.py` | UDP 广播自动发现（默认端口 `18766`，不广播 PIN） |
| `src/syncpulse/storage/paths.py` | 数据目录解析（支持 `SYNCPULSE_DATA_DIR`）与原子 JSON 写入 |
| `src/syncpulse/storage/config_store.py` | `settings.json` 读写（`schema_version`） |
| `src/syncpulse/storage/task_store.py` | `tasks.json` 与 `history.json`（上限 500 条）读写 |
| `src/syncpulse/storage/runtime_log.py` | 持久化滚动运行日志（`logs/syncpulse.log`，5 MB × 5，脱敏 PIN，异常钩子） |
| `src/syncpulse/ui/theme.py` | 全局 Qt QSS 样式与格式化辅助 |
| `src/syncpulse/ui/main_window.py` | 主窗口（左侧导航：同步任务、局域网设备、同步记录、运行日志、设置） |
| `src/syncpulse/ui/widgets/` | `TaskCard`、`EndpointPickerWidget`、`RemoteBrowserDialog`、`SelectiveTreeDialog`、`SyncRecordDetailDialog`、`MoveResolutionDialog` |
| `src/syncpulse/ui/dialogs/` | `TaskEditorDialog`、`DiffSyncDialog` |
| `tests/` | 单元测试、局域网环回集成测试、offscreen UI 冒烟测试 |
| `PROJECT_CONTEXT.md` | 顶部硬约束、当前进度与已定决策（切换阶段/压缩前必读） |
| `docs/` | `DEV_LOG.md`、`ARCHITECTURE.md`、`PROTOCOL.md`、`DECISIONS.md`、`ROADMAP.md`、`screenshots/` |
| `scripts/` | `build_exe.ps1`、`launch.ps1`、`capture_ui_screenshots.py` |
| `启动SyncPulse.bat` | Windows 一键双击启动入口（纯 ASCII，无黑窗） |

## 架构不变量（必须遵守）

1. **严格分层**：`src/syncpulse/core/` 与 `src/syncpulse/lan/` **绝不**导入 `PySide6`。
2. **UI 职责边界**：`src/syncpulse/ui/` 不直接执行同步磁盘读写或 HTTP 请求，一律通过 `core/`、`lan/`、`storage/` 完成；耗时扫描与执行必须在 `QThread` 中进行。
3. **UTF-8 路径安全**：LAN HTTP 接口的文件路径必须放在 UTF-8 query 参数或 JSON body 中，**绝不**放入 HTTP Header。
4. **版本化数据**：`settings.json`、`tasks.json`、`history.json` 均包含 `schema_version`；修改字段时保持向后兼容并提供默认值。
5. **安全默认**：UDP 发现包绝不携带 PIN；鉴权使用 `hmac.compare_digest`；删除默认 `trash`，UNC/不支持卷自动回退到 `.syncpulse_backup`。
6. **单文件标识**：单文件同步在 `ScanResult.entries` 与 `DiffItem.rel_path` 中统一使用 `SINGLE_FILE_KEY = "__SINGLE_FILE__"`。
7. **环境约定**：PowerShell 5.1 不支持 `&&`/`||`；依赖由 `uv` 管理，固定 Python 3.12。

## 常见改动去哪找（Where to Edit）

- **新增同步策略**：`core/models.py` (`SyncStrategy`) → `core/diff_engine.py` (`apply_strategy`) → `ui/dialogs/task_editor.py` 与 `diff_sync_dialog.py`。
- **新增后端协议（如 SFTP/WebDAV）**：`core/models.py` (`EndpointType`) → `core/endpoints.py`（实现 `SyncEndpoint` 并在 `create_endpoint` 注册）→ `ui/widgets/endpoint_picker.py`。
- **升级局域网协议**：`lan/protocol.py` → `lan/server.py` → `core/endpoints.py` (`LanPeerEndpoint`) → `docs/PROTOCOL.md` → `tests/test_lan_sync.py`。
- **新增 UI 页面**：`ui/main_window.py`（左侧导航与 `QStackedWidget`）→ 如需新组件放在 `ui/widgets/` 或 `ui/dialogs/`。
- **变更存储结构**：`storage/` + `core/models.py` → 递增 `schema_version` 并写迁移测试。

## 验证命令

```powershell
uv run ruff check src tests scripts
$env:QT_QPA_PLATFORM = "offscreen"
uv run pytest -v
uv run python -m syncpulse --self-check
```

## 维护约定

每次重要变更后：同步更新受影响的 `docs/*.md`、本文件（若结构/不变量变化）以及 `CHANGELOG.md`。

# SyncPulse 开发记录与开发者接手指南（DEV_LOG.md）

> 本文档面向**新接手的人类开发者**与**后续 AI 协作会话**。开工前请先阅读根目录 [PROJECT_CONTEXT.md](../PROJECT_CONTEXT.md)（硬约束与当前进度）与 [AGENTS.md](../AGENTS.md)（目录职责与修改入口）。

---

## 1. 当前项目状态快照

- **版本**：`v0.1.0`
- **定位**：Windows 开源桌面文件同步工具（MIT 协议），支持本机跨盘、Windows SMB 共享（`\\IP\Share`）与局域网双端直连（UDP 自动发现 + FastAPI 流式 HTTP `/api/v1`）。
- **技术栈**：Python 3.12（`uv` 管理）+ PySide6 + Pydantic v2 + FastAPI + Uvicorn + httpx + send2trash + pytest + ruff。

### 已完成能力矩阵

| 模块 | 状态 | 说明 |
|---|---|---|
| 核心模型与路径归一化 | ✅ 完成 | `core/models.py`，裸盘符 `d:` → `D:\`，Pydantic v2 校验 |
| 扫描引擎与忽略规则 | ✅ 完成 | `core/scanner.py`，整盘/目录/单文件（`__SINGLE_FILE__`）、跳过软链接、整盘自动忽略系统目录 |
| 端点抽象（本地/SMB/LAN） | ✅ 完成 | `core/endpoints.py`，流式分块读写、临时文件原子替换、`mtime` 还原 |
| 差异引擎与手动覆盖 | ✅ 完成 | `core/diff_engine.py`，`smart`（按需 SHA-256）/`hash`/`size_mtime`；一键左/右/双向合并/全部跳过 + 单文件/目录级覆盖 |
| 分阶段安全执行器 | ✅ 完成 | `core/executor.py`，先建目录 → 流式复制 → 先删文件后自底向上删目录；支持取消；UNC 回收站失败自动回退 `.syncpulse_backup` |
| 定时同步调度器 | ✅ 完成 | `core/scheduler.py`，后台轮询并防止同任务重入 |
| 局域网直连服务与自动发现 | ✅ 完成 | `lan/server.py` + `lan/discovery.py`，`hmac.compare_digest` PIN 鉴权，UDP 端口 `18766` 不广播 PIN |
| 版本化持久化 | ✅ 完成 | `storage/`，`settings.json`/`tasks.json`/`history.json`（上限 500 条）均含 `schema_version` |
| PySide6 桌面 GUI | ✅ 完成 | 首页任务卡片、新建/编辑任务、远程浏览器、差异对比工作台、局域网设备页、日志页、设置页 |
| 一键启动器与截图 QA | ✅ 完成 | `启动SyncPulse.bat`、`scripts/launch.ps1`、`scripts/capture_ui_screenshots.py`、`docs/screenshots/` |
| 自动化测试套件 | ✅ 完成 | `tests/` 共 15 项（模型/存储/扫描/差异/执行/局域网环回/offscreen UI 冒烟） |

### 已知边界 / 暂未实现（见第 5 节工单）

- 大文件尚为整文件流式覆盖，暂未做分块增量 delta 与断点续传。
- 暂未集成 `watchdog` 实时文件监听（当前为手动对比/同步 + 定时轮询）。
- 局域网直连当前为 HTTP + PIN 鉴权，暂未加 TLS 自签名证书加密。
- 暂未做系统托盘常驻与最小化到托盘。
- `TaskCard` 在超长无空格路径换行时，极少数字符在折行处可能贴近边界（已加 `ToolTip` 完整显示，可作为小优化项）。

---

## 2. 5 分钟快速上手（新开发者接手步骤）

### 环境准备

1. 固定 **Python 3.12** 与 **`uv`**（本机 `uv` 位于 `%USERPROFILE%\.local\bin`）。
2. PowerShell 5.1 **不支持** `&&` 和 `||`，请用 `;` 并检查 `$LASTEXITCODE`：
   ```powershell
   $env:PATH = "$env:USERPROFILE\.local\bin;$env:PATH"
   cd "d:\AI\ant\个人程序开发\数据同步"
   uv sync
   ```

### 启动软件界面

- **方式一（推荐日常使用）**：双击根目录 [启动SyncPulse.bat](../启动SyncPulse.bat)（纯 ASCII 脚本，无黑窗启动 `.venv\Scripts\pythonw.exe -m syncpulse`）。
- **方式二（PowerShell）**：`powershell -ExecutionPolicy Bypass -File scripts/launch.ps1`
- **方式三（命令行调试看日志）**：`uv run syncpulse`

### 开发验收 4 条必跑命令

```powershell
$env:PATH = "$env:USERPROFILE\.local\bin;$env:PATH"
uv run ruff check src tests scripts
$env:QT_QPA_PLATFORM = "offscreen"
uv run pytest -v
uv run python -m syncpulse --self-check
```

UI 改动后建议重跑截图脚本并肉眼核对 `docs/screenshots/*.png`：

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
uv run python scripts/capture_ui_screenshots.py
```

### 常用调试技巧

- **隔离测试数据目录**：设置环境变量 `$env:SYNCPULSE_DATA_DIR = "C:\temp\sp_dev"`，不会污染真实 `%APPDATA%\SyncPulse`。
- **单机测试局域网直连**：参考 [tests/test_lan_sync.py](../tests/test_lan_sync.py)，使用 `LanServer(..., bind_host="127.0.0.1", port=0)` 起临时环回服务。
- **打包 Windows `.exe`**：`powershell -ExecutionPolicy Bypass -File scripts/build_exe.ps1`（加 `-OneFile` 生成单文件）。

---

## 3. 架构红线与常见改动入口

详见 [PROJECT_CONTEXT.md](../PROJECT_CONTEXT.md) 顶部【硬约束与禁止项】与 [AGENTS.md](../AGENTS.md)。

- **新增同步策略**：`core/models.py` (`SyncStrategy`) → `core/diff_engine.py` (`apply_strategy`) → `ui/dialogs/task_editor.py` 与 `diff_sync_dialog.py`。
- **新增端点后端（如 SFTP/WebDAV）**：`core/models.py` (`EndpointType`) → `core/endpoints.py`（实现 `SyncEndpoint` 并注册到 `create_endpoint`）→ `ui/widgets/endpoint_picker.py`。
- **升级局域网协议**：`lan/protocol.py` → `lan/server.py` → `core/endpoints.py` (`LanPeerEndpoint`) → `docs/PROTOCOL.md` → `tests/test_lan_sync.py`。
- **新增 UI 页面**：`ui/main_window.py`（左侧导航 + `QStackedWidget`）→ 新组件放入 `ui/widgets/` 或 `ui/dialogs/`。
- **变更存储结构**：`storage/` + `core/models.py` → 递增 `schema_version` 并补迁移测试。

---

## 4. 迭代开发日志（时间倒序）

### 2026-12-30 · #010 — 修复镜像目标目录旧数据残留、Windows 只读/大目录删除与同步完成明细展示
- **背景 / 目标**：用户反馈「左→右镜像同步后右侧仍有以前存留的数据」，且希望同步完成后在界面直接看到哪些项被同步和删除。
- **根因定位（RCA）**：
  1. 源盘（`drive`）勾选若干项镜像到专用目标目录（`directory`）时，`compare_endpoints` 把 `selected_paths` 也传给了目标端扫描，导致目标目录中不在勾选列表里的旧文件/文件夹根本未被扫描和清理。
  2. `delete_local_entry` 永久删除未清除 Windows `READONLY` 属性，遇只读文件会报错残留；`executor.py` 对包含上万文件的整棵待删目录逐文件调用回收站极慢易中断。
  3. 直接镜像完成后主表保持空白，常规同步完成后又立刻 `start_scan()` 冲掉结果，导致用户看不到同步和删除了哪些文件。
- **改动文件**：`src/syncpulse/core/diff_engine.py`、`src/syncpulse/core/endpoints.py`、`src/syncpulse/core/executor.py`、`src/syncpulse/ui/dialogs/diff_sync_dialog.py`、`src/syncpulse/ui/main_window.py`、`tests/test_executor.py`、`tests/test_ui_smoke.py`。
- **关键实现**：
  - 新增 `should_scan_destination_full()` + `compare_endpoints(..., scan_destination_full=...)`（源=`drive`+`selected_paths` 且目标=`directory` 的镜像任务全扫目标目录清理旧残留；整盘目标仍保持 `False` 防误删）。
  - `delete_local_entry` 自动清除 Windows 只读属性；`executor.py` 新增 `_partition_collapsible_deletes()` 将全树待删目录折叠为整目录一次删除（有保留子项绝不折叠，整删失败自动回退逐项删除）。
  - `DiffSyncDialog` 同步完成后自动切换至「本次同步执行明细」视图，支持按 `全部 / 已同步 / 已删除 / 已原地移动 / 失败` 筛选与搜索，取消自动重扫冲掉结果。

### 2026-12-30 · #009 — 持久化滚动运行日志 + 全局异常捕获 + 内置「运行日志」查看页
- **背景 / 目标**：用户需要查看程序运行日志与异常堆栈，便于定位问题并针对性处理。
- **改动文件**：`src/syncpulse/storage/runtime_log.py`（新增）、`src/syncpulse/__main__.py`、`src/syncpulse/ui/app.py`、`src/syncpulse/core/diff_engine.py`、`src/syncpulse/core/executor.py`、`src/syncpulse/lan/server.py`、`src/syncpulse/lan/discovery.py`、`src/syncpulse/ui/dialogs/diff_sync_dialog.py`、`src/syncpulse/ui/main_window.py`、`tests/test_models_and_storage.py`、`tests/test_ui_smoke.py`、`scripts/capture_ui_screenshots.py`、`docs/screenshots/09_runtime_log.png`。
- **关键实现**：
  - `runtime_log.py`（纯 Python，无 PySide6 依赖）：写入 `<DATA_DIR>/logs/syncpulse.log`（5 MB × 5 份滚动保留）；`_PinRedactingFilter` 自动脱敏任何 `X-SyncPulse-Token`/`peer_token`/`lan_token`/`pin`；`install_exception_hooks()` 捕获主线程与工作线程未处理异常堆栈。
  - 核心引擎（扫描耗时/对比异常）、执行器（操作数/重试警告/逐项失败/完成耗时）、局域网服务（启停/鉴权失败 IP/端口错误）与弹窗异常全面接入结构化日志。
  - 主窗口新增「运行日志」页（`INFO`/`WARNING`/`ERROR` 语法着色、整条含堆栈筛选、关键词搜索、自动刷新、打开日志目录、导出、Windows 无锁安全清空）。
- **遇到的坑**：首轮测试发现 `MainWindow.__init__` 中 `_build_ui()` 调用 `switch_page(0)` 早于 `_log_refresh_timer` 创建导致 `AttributeError`；将 `_log_refresh_timer` 初始化提前至 `_build_ui()` 前后全量 29 项测试通过。

### 2026-12-30 · #008 — 镜像模式极速直通 + 双盘并行扫描 + 非模态同步窗口
- **背景 / 目标**：解决用户反馈的两大痛点：① 镜像模式走全量 `smart`（按需 SHA-256）+ 移动检测 + 串行扫描太慢且同步完还重扫；② 模态 `dlg.exec()` 锁死主程序，扫描/同步期间无法操作主界面或新建其他任务。
- **改动文件**：`src/syncpulse/core/diff_engine.py`、`src/syncpulse/ui/dialogs/diff_sync_dialog.py`、`src/syncpulse/ui/widgets/task_card.py`、`src/syncpulse/ui/main_window.py`、`tests/test_ui_smoke.py`、`scripts/capture_ui_screenshots.py`、`docs/screenshots/01_home_tasks.png`。
- **关键实现**：
  - `compare_endpoints` 改为 `ThreadPoolExecutor(max_workers=2)` 并行扫描左右双端（保持签名与警告顺序不变）。
  - `TaskCard` 对镜像任务显示 **「直接镜像同步」**（主按钮）+ **「对比」**（按需预览）。
  - 点击「直接镜像同步」弹简短确认（方向 + 删除策略），随后启动非模态 `DiffSyncDialog(fast_direct_mirror=True)` 与 `_FastMirrorWorker`：仅按 `size_mtime` 快速比对元数据（跳过 SHA-256 与移动检测），不渲染差异大表，直接执行并在窗口内 `result_banner` 非阻塞展示结果（不自动二次重扫）。
  - `MainWindow` 改用 `dlg.show()` 非模态独立顶层窗口（`parent=None` + `Qt.WindowType.Window` + `NonModal`），`_open_sync_dialogs` 按 `task_id` 去重并在退出时统一清理，同步运行中保护同任务免被误编辑/删除。

### 2026-12-30 · #007 — 左右独立双栏勾选 + 目标目录选择/新建 + 框架三态全选框
- **背景 / 目标**：修复「勾选同步内容」把左右两端混显在同一棵树、以及无法直接浏览/新建目标磁盘中具体存放目录的体验问题；同时增加边框内置三态「全选」复选框。
- **改动文件**：`src/syncpulse/ui/theme.py`、`src/syncpulse/ui/widgets/endpoint_picker.py`、`src/syncpulse/ui/widgets/selective_tree_dialog.py`、`src/syncpulse/ui/dialogs/task_editor.py`、`src/syncpulse/ui/dialogs/diff_sync_dialog.py`、`tests/test_ui_smoke.py`、`scripts/capture_ui_screenshots.py`、`docs/screenshots/02_task_editor.png`、`docs/screenshots/05_selective_tree.png`。
- **关键实现**：
  - `SelectiveTreeDialog` 彻底拆分为独立双栏：左→右（`backup_left_to_right`/`mirror_left`）为「左侧勾选源内容 | 右侧选择/新建目标目录」，右→左反之，双向合并为双独立勾选树（点击同名相对路径自动联动）。
  - 源端树顶部新增 `_TriStateSelectAllCheckBox`（边框内置全选条，半选/全选/未选准确同步，点击仅在全选与全不选间切换）。
  - 目标目录树支持「上级目录」与「新建文件夹…」（严格经 `SyncEndpoint.ensure_dir` 执行，本地/SMB/LAN 通用且遵守硬约束 1），确认后自动回填 `TaskEditorDialog` 与 `DiffSyncDialog` 的目标路径和类型。
  - **体验补齐（目标端与左侧一致）**：`_TargetDirPane` 增配**单选复选框**（`☐`/`☑` 勾选即选为目标，取消勾选回退到当前根，双击也可选择）、**「磁盘:」下拉切换框**（经 `SyncEndpoint.list_drives()`）、`_compute_initial_browse_root()` 对 `depth <= 2` 的浅层盘内路径默认以盘符根打开并自动展开勾选目标目录，且本机目标路径为空时直接拉起可用磁盘（优先避开源端盘符）。
- **视觉 QA 修复**：首轮截图检查发现 `"✓ 同步到此目录"` 在微软雅黑 offscreen 渲染中 `✓` 缺字成方块，已改为绿色纯中文 `"当前目标目录"` 并为路径框补充 `ToolTip`；复拍验证目标端复选框与「磁盘:」下拉框排版清晰无缺字。

### 2026-12-29 · #006 — 新增「仅备份」同步策略（只增改、绝不删除目标端）
- **背景 / 目标**：避免只有镜像同步导致误删目标端独有文件，满足纯备份归档场景。
- **改动文件**：`src/syncpulse/core/models.py`、`src/syncpulse/core/diff_engine.py`、`src/syncpulse/ui/theme.py`、`src/syncpulse/ui/dialogs/task_editor.py`、`src/syncpulse/ui/dialogs/diff_sync_dialog.py`、`src/syncpulse/ui/widgets/task_card.py`、`tests/test_scanner_and_diff.py`、`tests/test_executor.py`、`tests/test_ui_smoke.py`、`scripts/capture_ui_screenshots.py`。
- **行为要点**：新增 `backup_left_to_right` 与 `backup_right_to_left`——源端独有和修改文件复制到目标端，目标端独有文件强制 `skip`（零删除），位置移动项跟随基准边；任务编辑器中置顶显示，首页卡片绿色徽章与蓝色镜像徽章一眼区分。

### 2026-12-29 · #005 — 并发传输池 + 位置变化检测确认弹窗 + LAN `/api/v1/move` 零重传
- **背景 / 目标**：① 提升本机/局域网海量小文件吞吐；② 文件内容不变但存放位置变化时自动检出，弹窗让用户确认以哪边位置为准，并支持局域网零重传原地移动。
- **改动文件**：
  - `src/syncpulse/core/models.py`：扩展 `DiffStatus`（`moved`）、`DiffAction`（`move_right_to_left_path` / `move_left_to_right_path`）、`DiffItem`（位置与基线提示字段）及 `SyncResult`/`SyncHistoryEntry`（`moved_left`/`moved_right`）。
  - `src/syncpulse/core/endpoints.py`：新增 `move_local_entry`（防 `..`、防覆盖已有不同文件 `FileExistsError`、支持 Windows 大小写重命名）与 `LanPeerEndpoint.move_entry`；并将 `LanPeerEndpoint` 改为 `threading.local()` 线程隔离 `httpx.Client`（并发无共享连接池竞态）。
  - `src/syncpulse/lan/protocol.py`、`src/syncpulse/lan/server.py`：新增 `POST /api/v1/move`（PIN 鉴权、拦截 `..` 返回 `400`、目标冲突返回 `409`）；将 Uvicorn `timeout_keep_alive` 从默认 5s 提至 `30s`。
  - `src/syncpulse/storage/task_store.py`：新增版本化 `sync_state.json` 基线读写（删除任务同步清理）。
  - `src/syncpulse/core/diff_engine.py`：严格 1:1 非空文件 SHA-256 移动检测（0 字节与重复哈希副本绝不误配对），结合基线输出 `left_moved`/`right_moved`/`unknown`；`bidirectional_merge` 遇 `unknown` 默认跳过绝不瞎猜。
  - `src/syncpulse/core/executor.py`：阶段 1.5 原地移动（旧版对端 `404/405` 安全回退复制+删除）；阶段 2 `ThreadPoolExecutor(max_workers=4)` 并发复制 + 锁保护计数/明细/进度 + 瞬时断链（`WinError 10054`）最多 2 次幂等重试（失败时回滚本次进度字节）。
  - `src/syncpulse/ui/widgets/move_resolution_dialog.py`、`src/syncpulse/ui/dialogs/diff_sync_dialog.py`、`src/syncpulse/ui/theme.py`、`src/syncpulse/ui/main_window.py`：扫描检出移动项时**强制弹窗询问用户以哪边位置为准**，支持逐项改选与随时重开确认。
  - `tests/` & `scripts/capture_ui_screenshots.py`：新增 4 组严密测试（共 24 项），新增 `08_move_resolution.png`。
- **实测抓出的并发隐患与根因修复**：
  - 压测发现单 `httpx.Client` 多线程并发 + Uvicorn 默认 5s keep-alive 在 1000 文件突发上传时偶发 `1/1000` 的 `WinError 10054`。改为 `threading.local()` 独立客户端 + `timeout_keep_alive=30` + 幂等重试后，连续 3 轮 × 1000 局域网文件（3,000 文件）**全部 `errs=0`**。
- **前后性能实测对比（`%TEMP%` 隔离目录）**：
  - 本机 `1000×4KB`：`3.473s (288.0 个/秒)` → `1.747s (572.4 个/秒)`（**提速 2.0×**）
  - 局域网环回 `1000×4KB`：`12.277s (81.5 个/秒)` → `6.991~7.604s (131.5~143.0 个/秒)`（**提速约 1.7×**，3000/3000 零错误）
  - 局域网环回 `256MB` 移动位置：`1.414s` 重传 → **`172.08 ms` / `bytes_transferred = 0`**

### 2026-12-29 · #004 — 持久化同步记录（文件级明细、重启保留、防损坏与 CSV 导出）
- **背景 / 目标**：用户要求留下同步记录，下次打开软件依然保留。
- **改动文件**：
  - `src/syncpulse/core/models.py`：新增 `SyncOperationRecord`（`MAX_RECORDED_OPERATIONS = 2000`），向后兼容扩展 `SyncResult` 与 `SyncHistoryEntry`（含来源/目标标签、勾选范围、触发方式、文件级明细）。
  - `src/syncpulse/core/executor.py`：为每次建目录、复制、删除（含成功与失败）写入 `result.operations`。
  - `src/syncpulse/storage/task_store.py`：修复单条损坏数据清空整份 JSON 的隐患（逐条校验 + 损坏文件自动备份 `.corrupt.<timestamp>`）；新增 `record_sync_failure` 与 `export_history_csv`（UTF-8-SIG 兼容 Excel）。
  - `src/syncpulse/ui/widgets/sync_record_dialog.py`：新增同步记录详情弹窗（展示汇总与可搜索的文件级操作明细表）。
  - `src/syncpulse/ui/dialogs/diff_sync_dialog.py`、`src/syncpulse/ui/widgets/task_card.py`、`src/syncpulse/ui/main_window.py`：修复同步后内存 `self.task` 未刷新可能覆盖 `last_sync_*` 的隐藏 Bug；卡片新增「记录」快捷跳转按钮；「同步日志」升级为「同步记录」（显示磁盘存储路径、按任务/状态/关键词筛选、查看详情、打开目录、导出 CSV）；定时任务异常也留痕。
  - `tests/` & `scripts/capture_ui_screenshots.py`：新增重启持久化/旧版兼容/损坏备份/CSV 导出/UI 重启后查看记录测试，新增 `06_sync_records.png`、`07_record_detail.png`。
- **视觉 QA 修复**：截图巡检发现筛选栏「任务:」「状态:」标签排在了两个下拉框前面，已调整为正确配对顺序并复拍验证。

### 2026-12-29 · #003 — 磁盘/目录局部勾选同步（未勾选的不扫描、不同步、不误删）
- **背景 / 目标**：用户选中整个磁盘后，不是同步全盘，而是需要勾选指定文件夹/文件，未勾选的不同步。
- **改动文件**：
  - `src/syncpulse/core/models.py`：新增 `normalize_selected_paths`（归一化、去重、父目录折叠冗余子路径、拦截 `..`/绝对路径/盘符）与 `SyncTask.selected_paths`（默认 `[]` 向后兼容）。
  - `src/syncpulse/core/scanner.py`：`scan_local_path` 增加 `selected_paths`，非空时只遍历已勾选子树/文件，**不扫描整盘**。
  - `src/syncpulse/core/endpoints.py`、`src/syncpulse/core/diff_engine.py`、`src/syncpulse/lan/protocol.py`、`src/syncpulse/lan/server.py`：端到端透传 `selected_paths`（向后兼容默认值 `[]`）。
  - `src/syncpulse/ui/widgets/selective_tree_dialog.py`：新增懒加载三态勾选树弹窗（支持本机/SMB/局域网双端合并展示、搜索、全选/全取消、父子三态联动与深层已选路径自动展开）。
  - `src/syncpulse/ui/widgets/endpoint_picker.py`、`src/syncpulse/ui/dialogs/task_editor.py`、`src/syncpulse/ui/widgets/task_card.py`、`src/syncpulse/ui/dialogs/diff_sync_dialog.py`、`src/syncpulse/ui/main_window.py`：接入勾选入口、状态徽章、整盘未勾选保存前防误操作弹窗、差异工作台「调整勾选…」实时重扫，以及定时任务透传。
  - `tests/test_scanner_and_diff.py`、`tests/test_executor.py`、`tests/test_lan_sync.py`、`tests/test_ui_smoke.py`、`scripts/capture_ui_screenshots.py`：补齐单测、本机/LAN 集成测、UI 三态勾选冒烟测与 `05_selective_tree.png` 截图验收。
- **遇到的坑与解法**：
  - 大盘若一次性扫描全树会卡顿：`SelectiveTreeDialog` 采用占位子节点 + `itemExpanded` 按需调用 `endpoint.list_children`。
  - 勾选树三态联动易触发 Qt `itemChanged` 重入循环：通过 `_updating_checks` 守卫彻底避免递归风暴。
  - 截图巡检发现 `DiffSyncDialog` 头部 `全部内容` 徽章纵向拉伸：已设置 `QSizePolicy.Fixed` 高度与 `AlignVCenter`。

### 2026-12-29 · #002 — 上下文硬约束固化、一键启动器、真实界面截图 QA 与开发接手文档
- **背景**：首轮交付虽然跑通了 offscreen 测试，但缺少双击启动入口、真实渲染截图校验与开发者接手日志。
- **主要改动**：
  1. 新建 [PROJECT_CONTEXT.md](../PROJECT_CONTEXT.md)，在顶部固化 7 条【硬约束与禁止项】、进度清单与已定决策。
  2. 新建纯 ASCII 的 [启动SyncPulse.bat](../启动SyncPulse.bat) 与 [scripts/launch.ps1](../scripts/launch.ps1)，并在 `pyproject.toml` 增补 `[project.gui-scripts]`（`syncpulse-gui`）。
  3. 新建 [scripts/capture_ui_screenshots.py](../scripts/capture_ui_screenshots.py)，使用临时隔离目录渲染 4 张真实界面截图（首页任务、任务编辑器、差异工作台、局域网设备页）到 `docs/screenshots/`。
  4. **视觉 QA 发现并修复的 4 个真实 UI 问题**：
     - offscreen 环境未加载中文字体导致方块字：在截图脚本中显式注册 `C:\Windows\Fonts\msyh.ttc`。
     - `TaskCard` 超长路径把操作按钮挤出右侧视野：开启 `wordWrap` + `QSizePolicy.Ignored` + `ToolTip`，并关闭 `tasks_scroll` 横向滚动条。
     - `tasks_container` 使用内联 `setStyleSheet` 影响子按钮 `PrimaryButton` 渲染：改为 `objectName="TasksContainer"` 并统一写入 `theme.py`。
     - `⇄` / `↔` 在微软雅黑缺字显示方块：统一替换为全字体兼容的 `←→`；差异表第 2 列加宽至 `168px`；修复首页 `home_lan_badge` 纵向拉伸。
  5. **实机启动捕获并修复 `pythonw.exe` 闪退致命 Bug**：在双击无黑窗入口（`pythonw.exe`）与 PyInstaller `--windowed` `.exe` 下，`sys.stdout`/`sys.stderr` 为 `None`，`uvicorn.Config` 默认日志初始化调用 `sys.stdout.isatty()` 直接崩溃（`AttributeError: 'NoneType' object has no attribute 'isatty'`）。已在 `src/syncpulse/lan/server.py` 增加 `log_config=None` 彻底修复，实机启动验证 `pythonw.exe`（PID `13100`、`HWND 3801204`、`Responding: True`）。
  6. 新建本文档 `docs/DEV_LOG.md`，同步更新 `README.md`、`AGENTS.md`、`CHANGELOG.md`。
- **遗留小项**：`TaskCard` 中极长无空格临时路径折行处贴边（已有 `ToolTip` 兜底，后续可改为 `QFontMetrics.elidedText`）。

### 2026-12-29 · #001 — SyncPulse v0.1.0 从零构建与首轮验收
- **主要改动**：搭建 `pyproject.toml`、`core/`、`lan/`、`storage/`、`ui/`、`tests/`（15 项全绿）及开源基础文档（`LICENSE`、`README.md`、`CONTRIBUTING.md`、`CHANGELOG.md`、`AGENTS.md`、`docs/`）。
- **遇到的 6 个真实技术坑与解法**：
  1. **Windows 裸盘符相对路径陷阱**：`Path("D:")` 会被解析成 D 盘当前工作目录而非根目录；在 `normalize_windows_path` 中强制把 `[A-Za-z]:` 归一化为 `D:\`。
  2. **HTTP Header 编码限制**：Starlette/httpx 要求 Header 为 latin-1，放中文路径直接崩溃；强制规定所有路径走 UTF-8 Query 或 JSON Body。
  3. **UNC 共享路径不支持回收站**：`send2trash` 对 `\\IP\Share` 或异常卷报错；`delete_local_entry` 自动回退到 `.syncpulse_backup/<timestamp>/...` 并在结果中写明备注。
  4. **整盘扫描系统目录权限异常**：`os.scandir` 遇 `$RECYCLE.BIN`、`System Volume Information` 会抛 `PermissionError`；整盘模式自动叠加 `DEFAULT_DRIVE_IGNORES`，逐项捕获异常写入 `ScanResult.warnings` 不中断扫描。
  5. **Ruff 规则提示（`UP017` 与 `B008`）**：将 `timezone.utc` 改为 Python 3.12 `datetime.UTC`，将 FastAPI `Query("directory")` 改为 `Annotated[TargetKind, Query()] = "directory"`。
  6. **Qt 主线程卡顿风险**：扫描、对比、流式复制/删除全部下沉至 `QThread` Worker（`_ScanWorker` / `_ExecuteWorker`），UI 只消费进度信号。

---

## 5. 下一阶段可直接认领工单（v0.2.0 Backlog）

| 编号 | 标题 | 涉及文件 | 实现思路 | 验收标准 |
|---|---|---|---|---|
| `T-01` | GitHub Actions CI | `.github/workflows/ci.yml` | Windows runner + `uv` 自动跑 `ruff`、`pytest`、`--self-check` | PR 推送后自动绿灯 |
| `T-02` | 系统托盘常驻与通知 | `ui/main_window.py`、`ui/app.py` | 增加 `QSystemTrayIcon`，关闭窗口时可选最小化到托盘，定时同步完成弹气泡 | 托盘右键可唤起/退出且服务正常释放 |
| `T-03` | `TaskCard` 路径省略优化 | `ui/widgets/task_card.py` | 对超长路径使用 `QFontMetrics.elidedText(..., ElideMiddle)` 保留盘符与末级目录 | 940px 窗口下零裁剪、悬浮可看全路径 |
| `T-04` | 大文件断点续传 | `core/endpoints.py`、`lan/server.py`、`docs/PROTOCOL.md` | 增加 Range / offset 上传与 `.syncpulse_part` 续传记录（需先确认协议变更） | 模拟中断后恢复传输并保持 SHA-256 一致 |
| `T-05` | 可选实时文件监听 | `pyproject.toml`（需确认加 `watchdog`）、`core/watcher.py` | 按任务开关监听变更，防抖合并后触发差异对比或自动同步 | 文件增改后在防抖窗口内触发任务 |

---

## 6. 开发日志追加模板

每次完成新阶段后，在「第 4 节」顶部复制追加：

```markdown
### YYYY-MM-DD · #编号 — 简短标题
- **背景 / 目标**：
- **改动文件**：
- **遇到的坑与解法**：
- **验收命令与结果**：（贴真实命令与通过摘要）
- **遗留 / 下一步**：
```

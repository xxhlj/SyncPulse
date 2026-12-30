# SyncPulse 项目上下文（PROJECT_CONTEXT.md）

> **强制读取约定**：任何 AI 会话或维护者在切换阶段、上下文压缩后、或做关键修改前，**必须先重读本文件并简短核对顶部硬约束**。上下文压缩时**必须逐条原样保留【硬约束与禁止项】与【已定决策】**，严禁省略或推翻。

---

## 【硬约束与禁止项】

1. **严守分层与核心契约（核心边界不可乱动）**
   - `src/syncpulse/core/`、`src/syncpulse/lan/`、`src/syncpulse/storage/` **严禁**导入 `PySide6` 或任何 UI 模块。
   - `src/syncpulse/ui/` 不得直接做同步磁盘读写或 LAN HTTP 请求；扫描、哈希与执行必须在 `QThread` 中进行，禁止阻塞主线程。
   - 单文件键 `SINGLE_FILE_KEY = "__SINGLE_FILE__"` 与 Windows 裸盘符归一化（`d:` → `D:\`）为核心契约，未经确认不得改动。
2. **协议与数据存储保持向后兼容**
   - LAN HTTP `/api/v1/*` 接口路径、参数/返回值结构、UDP 自动发现报文（默认端口 `18766`）未经确认不得破坏性修改；**所有文件路径必须放 UTF-8 Query 或 JSON Body，严禁放入 HTTP Header**。
   - `settings.json`、`tasks.json`、`history.json` 必须保留 `schema_version` 并原子写入，不得擅自删除或改名既有字段；确需变更须先征求确认并补迁移逻辑。
3. **安全默认红线（不得降级）**
   - UDP 发现广播绝不携带 PIN；鉴权必须使用 `hmac.compare_digest`；服务端必须拦截 `..` 路径逃逸。
   - 删除默认 `trash`，UNC 共享或不支持回收站的卷自动回退到 `.syncpulse_backup`，禁止静默改为永久删除。
4. **不擅自加依赖或改构建配置**
   - 固定 Python 3.12 + `uv` 管理；未经用户确认，禁止在 `pyproject.toml` / `uv.lock` 中新增第三方库、升级依赖版本或擅自修改打包构建配置。
5. **不越界修改（只动当前任务相关代码）**
   - 只修改与当前任务直接相关的文件；禁止顺手重构、全库格式化、重命名或删除无关文件；不把运行期数据或 `.syncpulse_backup` 写入源码区。
6. **代码风格统一，严禁删测试或绕过检查**
   - 禁止通过删除/弱化测试、添加无理 `# noqa` / `--no-verify` 等方式“糊弄通过”。
   - 严格遵循 `ruff`（Python 3.12、`line-length = 100`、`E/F/I/UP/B`）、UTF-8 编码（完整支持中文路径）以及 Windows PowerShell 5.1 语法（不用 `&&`/`||`）。
7. **不猜不硬编 + 真实验收 + 上下文强制同步**
   - 遇到需求不清、多套架构方案或破坏性操作前，先停下询问确认，不自行假设。
   - 每次改动后必须实跑以下全部验收命令并核对真实输出（UI 改动需实机启动或截图验收）：
     - `uv run ruff check src tests scripts`
     - `$env:QT_QPA_PLATFORM = "offscreen"; uv run pytest -v`
     - `uv run python -m syncpulse --self-check`
   - 每完成一个阶段同步更新 `PROJECT_CONTEXT.md` 顶部的【当前进度】与【已定决策】；每次上下文压缩、切换阶段或做关键修改前，必须先重读 `PROJECT_CONTEXT.md` 并简短核对硬约束；压缩时逐条原样保留硬约束与已定决策，严禁省略或推翻。

---

## 【当前进度】

- **当前阶段**：全部阶段完成（已闭环验收）
- **更新时间**：2026-12-29
- **阶段清单**：
  - [x] **v0.1.0 核心交付**：`core/`、`lan/`、`storage/`、`ui/`、15 项 pytest 测试、MIT 开源基础文档
  - [x] **一键启动器与截图 QA**：`启动SyncPulse.bat`、`scripts/launch.ps1`、`scripts/capture_ui_screenshots.py`、`docs/screenshots/`（4 张实渲染图，并已修复卡片溢出/PrimaryButton 样式/`⇄` 缺字/徽章拉伸）
  - [x] **Phase 1**：写入 `PROJECT_CONTEXT.md` 顶部【硬约束与禁止项】与【已定决策】
  - [x] **Phase 2**：编写 `docs/DEV_LOG.md`（开发记录与接手指南），同步更新 `README.md`、`AGENTS.md`、`CHANGELOG.md`
  - [x] **Phase 3**：实机验证 `pythonw.exe -m syncpulse` 拉起真实窗口（发现并修复 `uvicorn` 在 `sys.stdout=None` 下的崩溃 `log_config=None`；复测 PID `13100`、`HWND 3801204`、`Responding: True`；工具命令会话结束时会回收子进程，用户双击 `启动SyncPulse.bat` 即可常驻打开）
  - [x] **Phase 4**：全量通过 `ruff check src tests scripts`、`pytest -v`（15 passed）、`--self-check`、分层检查与产物检查
  - [x] **Phase 5（局部勾选同步）**：支持选择磁盘/目录后通过懒加载三态勾选树（`SelectiveTreeDialog`）只同步已勾选项，未勾选的不扫描、不复制、不被镜像删除；同步支持 LAN `/api/v1/scan`、首页徽章、任务编辑器整盘防误全盘提示及差异工作台即时调整勾选
  - [x] **Phase 6（持久化同步记录）**：每次手动/定时同步（含失败/取消）自动写入 `%APPDATA%\SyncPulse\history.json`（含文件级操作明细，上限 2000 条/次、500 次记录）；重启保留；防损坏备份与旧记录向后兼容；支持按任务/状态/关键词筛选、详情弹窗、打开目录与导出 UTF-8-SIG CSV
  - [x] **Phase 7（并发传输池 + 位置变化检测与确认弹窗 + LAN `/api/v1/move`）**：`executor.py` 阶段 2 引入 `ThreadPoolExecutor(max_workers=4)` 并发复制；严格 1:1 非空 SHA-256 移动检测 + `sync_state.json` 基线提示 + 弹窗 `MoveResolutionDialog` 让用户确认以哪边位置为准；新增 `POST /api/v1/move` 零重传原地移动（防覆盖/防 `..`/支持 Windows 大小写重命名/兼容旧对端回退）
  - [x] **Phase 8（仅备份同步策略）**：新增 `backup_left_to_right` 与 `backup_right_to_left`（只增改目标端，绝不删除目标端独有文件）；首页绿/蓝徽章区分仅备份与镜像，任务编辑器置顶仅备份，差异工作台与目录右键菜单均支持一键切换
  - [x] **Phase 9（左右独立双栏勾选 + 目标目录选择 + 框架全选框 + 目标复选框/切盘）**：重构 `SelectiveTreeDialog` 为左右独立双栏（不再混显「仅左侧/仅右侧」），随策略自动切换源端勾选树与目标目录树；源端树顶部内置三态「全选（当前端全部内容）」复选框；目标端树同步升级为**单选复选框树**（`☐`/`☑` 勾选即选为目标，取消自动回退根）+ **「磁盘:」切换下拉框**（本机/LAN 通用）+ **浅路径默认展开到盘符根** + **本机目标为空时直接拉起可用磁盘** + 「上级目录」与经 `SyncEndpoint.ensure_dir` 的「新建文件夹…」；`TaskEditorDialog` 与 `DiffSyncDialog` 同步回填目标目录与类型
  - [x] **Phase 10（极速直接镜像 + 双盘并行扫描 + 非模态同步窗口）**：`compare_endpoints` 改为 `ThreadPoolExecutor(max_workers=2)` 并行扫描双端；镜像任务卡片提供「直接镜像同步」（主按钮，简短确认后走 `_FastMirrorWorker`：仅 `size_mtime` 元数据快比、跳过 SHA-256 与移动检测、不渲染大表、完事不重扫、非阻塞结果条）+「对比」（可选完整预览）；`DiffSyncDialog` 改为非模态独立窗口，扫描/同步期间主窗口可自由点击、切页与新建同步任务
  - [x] **Phase 11（持久化滚动运行日志 + 全局异常捕获 + 内置「运行日志」页）**：新增纯 Python `storage/runtime_log.py`（`logs/syncpulse.log`，5 MB × 5 份滚动保留，自动脱敏 PIN/token，捕获主线程与工作线程未捕获异常堆栈）；在启动/核心扫描/执行器/局域网服务/弹窗关键节点接入结构化日志；主窗口新增「运行日志」导航页（语法着色、按级别/关键词筛选保留完整堆栈、自动刷新、打开目录、导出、安全清空）
  - [x] **Phase 12（镜像目标目录旧残留清理 + 整目录极速安全删除 + 同步完成明细视图）**：新增 `should_scan_destination_full()` 与 `compare_endpoints(..., scan_destination_full=...)`，对「源盘局部勾选 → 专用目标目录」镜像任务全量扫描目标目录彻底清理旧存留数据（整盘目标仍严守保护）；`delete_local_entry` 自动清除 Windows 只读属性防删不掉；`executor.py` 对全树待删目录折叠整目录一次删除（失败自动回退逐项删除，保护部分跳过子项）；同步窗口支持最小化/最大化且不置顶，并在任何同步完成后直接切换展示「本次同步执行明细」（支持按已同步/已删除/移动/失败筛选与搜索，不再自动重扫冲掉结果）

---

## 【已定决策】

1. **软件形态（1.A）**：Windows 桌面端，Python 3.12（`uv` 管理）+ PySide6，支持直接运行及 PyInstaller 打包 `.exe`。
2. **局域网模式（2.A）**：双模支持——Built-in 直连（FastAPI + Uvicorn + httpx `/api/v1` 流式 HTTP + UDP 端口 `18766` 自动发现 + 6 位 PIN 鉴权）+ 兼容 Windows SMB 共享路径（`\\IP\Share`）。
3. **差异对齐策略（3.A）**：对比后展示差异工作台，支持一键切换「以左边为准（左→右镜像）」「以右边为准（右→左镜像）」「双向合并（保留较新）」「全部跳过」，并支持单文件下拉改选方向与目录级右键/工具栏批量指定方向。
4. **同步触发（4.A）**：以手动对比/同步为主，支持单任务可选定时自动同步间隔。
5. **安全删除策略**：默认 `trash`（回收站）；UNC 共享或不支持卷自动回退到 `.syncpulse_backup/<timestamp>/...`，执行前弹窗确认汇总。
6. **开源与上下文治理**：通过 `PROJECT_CONTEXT.md`（硬约束/进度/决策）+ `AGENTS.md`（结构地图）+ `docs/DEV_LOG.md`（开发记录/避坑/可认领工单）保持长期可接手。
7. **界面交付标准**：提供纯 ASCII 的 `启动SyncPulse.bat` 一键双击无黑窗启动与 `scripts/capture_ui_screenshots.py` 截图 QA 工具。
8. **磁盘/目录局部勾选同步**：`SyncTask.selected_paths`（默认 `[]` 保持向后兼容，经 `normalize_selected_paths` 归一化并拦截 `..`/盘符绝对路径）。非空时仅扫描并对比已勾选子树/文件，未勾选内容不复制、不被镜像删除；整盘任务未勾选时保存前二次确认防误操作。
9. **持久化同步记录（重启保留）**：`SyncHistoryEntry` 向后兼容新增 `left_label`/`right_label`/`selected_paths`/`trigger`/`operations`（上限 2000 条明细/次，严禁写入 PIN）；`TaskStore` 逐条校验容错并对损坏 JSON 自动备份 `.corrupt.<ts>`；手动/定时异常均调用 `record_sync_failure` 留痕；执行完成后刷新内存 `self.task` 防止后续改勾选覆盖 `last_sync_*`。
10. **并发传输 + 位置移动检测与确认**：`executor.py` 使用有界 `ThreadPoolExecutor`（默认 4 并发）加速小文件复制，并用锁保护统计/明细/进度。内容不变位置变化仅对非空且严格 1:1 SHA-256 匹配的文件识别为 `moved`（跳过 0 字节和重复哈希副本）；在 UI 扫描完成时**弹窗询问用户以哪边位置为准**（`MoveResolutionDialog`），无人值守定时任务对未知方向默认 `skip`；用户已批准新增向后兼容 `POST /api/v1/move`（拦截 `..`、拒绝覆盖不同文件、支持 Windows 大小写重命名、遇旧对端安全回退复制+删除）。
11. **仅备份策略（只增改、绝不删除）**：`SyncStrategy` 与 `StrategyChoice` 新增 `backup_left_to_right` / `backup_right_to_left`，保持既有镜像/双向策略 100% 兼容。仅备份模式下目标端独有文件强制 `skip`，绝不生成删除操作。
12. **左右独立双栏选择 + 目标目录指定 + 框架全选框 + 目标复选框与切盘（2026-12-30）**：`SelectiveTreeDialog` 彻底取消单树混显，改为左右独立双栏（左→右时左树勾选同步内容、右树选/建目标目录；右→左反之；双向合并两树各自独立展示并联动同名相对路径）。源端树框顶部集成三态「全选」复选框（`_TriStateSelectAllCheckBox` 点击在全选/全不选间切换，程序态显示半选）；目标端目录树每项提供**单选复选框**、**「磁盘:」下拉切换**（经 `SyncEndpoint.list_drives`）、浅层路径（`depth <= 2`）默认以盘符根打开保留同盘兄弟目录可见，且本机目标为空时直接进入可浏览状态；新建文件夹一律经 `SyncEndpoint.ensure_dir` 执行（严守 UI 分层不变量）。
13. **极速直接镜像（1A/2A）与非模态同步窗口（2026-12-30）**：镜像任务（`mirror_left`/`mirror_right`）主按钮为「直接镜像同步」，弹一句简短确认（方向 + 删除策略）后立即走 `_FastMirrorWorker`：`compare_mode="size_mtime"` + `detect_moves=False` 并行快扫元数据（跳过慢速 SHA-256 与大表渲染），直接执行 `execute_diff_items`，结束后仅用窗口内 `result_banner` 非阻塞汇报且不二次重扫；卡片另保留「对比」按钮供按需预览。所有 `DiffSyncDialog` 均以非模态独立窗口打开（`parent=None` + `Qt.WindowType.Window` + `NonModal`），按 `task_id` 追踪防重复打开，运行中拦截同任务编辑/删除，主程序全程可操作与新建任务。
14. **持久化滚动运行日志（2026-12-30）**：使用标准库 `RotatingFileHandler` 写入 `<DATA_DIR>/logs/syncpulse.log`（5 MB × 5 份），通过 `_PinRedactingFilter` 自动脱敏 `X-SyncPulse-Token`/`peer_token`/`lan_token`/`pin`，并安装 `sys.excepthook` 与 `threading.excepthook` 捕获未处理异常堆栈；UI 新增独立「运行日志」页（`switch_page(3)`，`设置` 顺延为 `4`），按整条日志+堆栈分组筛选。
15. **镜像目标目录旧残留清理 + 整目录折叠删除 + 同步完成明细视图（2026-12-30）**：当 `mirror_left`（源=`drive`+`selected_paths`、目标=`directory`）或对称 `mirror_right` 时，`should_scan_destination_full()` 返回 `True` 令目标目录全量扫描以彻底清理旧存留文件/目录（整盘目标始终 `False` 保安全）；`delete_local_entry` 清除 Windows 只读属性；`executor.py` 对全树待删目录整目录一次删除（失败回退逐项）；`DiffSyncDialog` 同步完成后直接展示 `result.operations`（含全部/已同步/已删除/移动/失败筛选与搜索）且不再自动重扫覆盖视图。

---

## 【核心结构与验收命令】

| 路径 | 职责 |
|---|---|
| `src/syncpulse/core/` | 纯 Python 同步引擎（模型、扫描、端点抽象、差异对比、执行器、调度器） |
| `src/syncpulse/lan/` | 纯 Python FastAPI `/api/v1` 服务与 UDP 自动发现 |
| `src/syncpulse/storage/` | 版本化 JSON 存储（`settings.json`、`tasks.json`、`history.json`） |
| `src/syncpulse/ui/` | PySide6 桌面 GUI（主窗口、任务卡片、任务编辑器、差异工作台、远程浏览器） |
| `tests/` | 单元测试、局域网环回集成测试、offscreen UI 冒烟测试 |
| `docs/` | `DEV_LOG.md`、`ARCHITECTURE.md`、`PROTOCOL.md`、`DECISIONS.md`、`ROADMAP.md`、`screenshots/` |
| `scripts/` | `build_exe.ps1`、`launch.ps1`、`capture_ui_screenshots.py` |
| `启动SyncPulse.bat` | Windows 一键双击启动入口（无黑窗） |

```powershell
$env:PATH = "$env:USERPROFILE\.local\bin;$env:PATH"
uv run ruff check src tests scripts
$env:QT_QPA_PLATFORM = "offscreen"
uv run pytest -v
uv run python -m syncpulse --self-check
```

# Architecture

## 分层设计

```text
┌──────────────────────────────────────────────────────────┐
│                 ui/ (PySide6 Desktop GUI)                │
│  MainWindow · TaskCard · TaskEditor · DiffSyncDialog     │
└──────────────────────────┬───────────────────────────────┘
                           │ calls via QThread workers
┌──────────────────────────▼───────────────────────────────┐
│              core/ (Pure Python Sync Engine)             │
│  models · scanner · endpoints · diff_engine · executor   │
│  scheduler                                               │
└───────────┬──────────────────────────────┬───────────────┘
            │                              │
┌───────────▼────────────┐   ┌─────────────▼───────────────┐
│  storage/ (JSON Store) │   │  lan/ (FastAPI + UDP)       │
│  settings/tasks/history│   │  server · discovery · proto │
└────────────────────────┘   └─────────────────────────────┘
```

### 硬性边界
- `core/`、`lan/`、`storage/` 均不依赖 `PySide6`，可在无头环境或 CLI 中独立测试与复用。
- 所有端点统一实现 `SyncEndpoint` 抽象接口：本地盘、本地目录、单文件、Windows SMB 共享 (`\\IP\Share`) 走 `LocalEndpoint`；双端局域网直连走 `LanPeerEndpoint`。

## 同步流水线

1. **扫描 (`scanner` / `endpoint.scan`)**
   - 迭代 `os.scandir`，跳过符号链接与系统/备份目录。
   - 整盘模式自动叠加 `DEFAULT_DRIVE_IGNORES`。
   - 单文件模式使用 `SINGLE_FILE_KEY = "__SINGLE_FILE__"` 作为内部键，目标文件尚未存在时返回 `root_exists=False`。
2. **对比 (`diff_engine.compare_endpoints`)**
   - 合并左右键集合，生成 `left_only`、`right_only`、`modified_left_newer`、`modified_right_newer`、`modified_conflict`、`identical`。
   - `smart` 模式下：大小不同直接判定修改；大小相同且修改时间差 ≤ 2s 判定一致；大小相同且时间差 > 2s 时按需拉取两端 SHA-256。
3. **策略与手动覆盖**
   - 支持一键套用 `mirror_left`、`mirror_right`、`bidirectional_merge`、`skip_all`。
   - 用户可在差异表中对单文件改选操作，或对所在目录批量应用方向策略。
4. **安全执行 (`executor.execute_diff_items`)**
   - 阶段 1：自顶向下创建目标目录。
   - 阶段 2：流式分块复制文件（写临时文件 → 原子 `os.replace` → 还原 `mtime`），每个分块检查 `cancel_event`。
   - 阶段 3：先删文件，再自底向上删除目录（遵守 `trash` / `backup` / `permanent` 策略）。
   - 单个条目失败记录到 `SyncResult.errors`，不中断其余条目。

## 线程模型（Qt）

- UI 主线程负责渲染与状态更新，不执行网络/大文件 I/O。
- `LanServer` 运行在独立 daemon 线程（uvicorn 事件循环）。
- `LanDiscovery` 运行在独立 daemon 线程（UDP 广播与接收）。
- `TaskScheduler` 运行在独立 daemon 线程，通过 Qt Signal 通知主线程触发定时同步。
- `DiffSyncDialog` 的扫描与执行通过 `QThread` Worker 异步执行并实时回传进度信号。

## 持久化

默认数据目录为 `%APPDATA%\SyncPulse`（可通过环境变量 `SYNCPULSE_DATA_DIR` 覆盖，便于测试与便携模式）：
- `settings.json`：设备信息、局域网端口、配对码、默认删除策略（含 `schema_version`）。
- `tasks.json`：任务列表（含 `schema_version`）。
- `history.json`：最近 500 条同步记录（含 `schema_version`）。

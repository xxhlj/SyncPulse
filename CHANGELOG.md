# Changelog

All notable changes to SyncPulse will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-12-29

### Added
- Thorough mirror cleanup for drive-selected-to-directory tasks, fast subtree deletion, Windows read-only delete handling, and post-sync execution detail view:
  - Added `should_scan_destination_full()` and `compare_endpoints(..., scan_destination_full=...)` so mirroring selected folders from a drive into a dedicated target directory cleans old leftover items outside `selected_paths` while keeping whole-drive destinations protected.
  - Added automatic Windows `READONLY` clearing in `delete_local_entry` and safe whole-subtree directory delete collapsing in `executor.py` (with per-item fallback on error).
  - Upgraded `DiffSyncDialog` to display a filterable post-sync execution detail table (`全部 / 已同步 / 已删除 / 已原地移动 / 失败`) immediately after both fast mirror and regular sync runs, and fixed sync window flags (`Minimize` / `Maximize` buttons, non-topmost).
- Persistent rotating application runtime log (`storage/runtime_log.py`) & in-app `运行日志` page:
  - Writes UTF-8 rotating logs to `<DATA_DIR>/logs/syncpulse.log` (5 MB × 5 backups) with automatic PIN/token redaction (`_PinRedactingFilter`) and global `sys.excepthook` / `threading.excepthook` crash capture.
  - Instruments startup, parallel scan/diff, executor retries/errors, LAN HTTP/UDP services, and dialog errors/cancellations.
  - Adds a dedicated `运行日志` navigation page with level syntax highlighting, traceback-preserving level/keyword filtering, auto-refresh, open log folder, export, and Windows-safe clear.
- Fast direct mirror mode, parallel dual-endpoint scanning, and non-modal sync windows:
  - `compare_endpoints` now scans Left and Right endpoints concurrently using `ThreadPoolExecutor(max_workers=2)`.
  - Mirror task cards (`mirror_left` / `mirror_right`) expose a primary `直接镜像同步` button (brief confirmation -> metadata-only `size_mtime` comparison, no SHA-256 reads, no move detection, no large table build, non-blocking completion banner, no post-sync rescan) plus a secondary `对比` button for optional full diff preview.
  - `DiffSyncDialog` now opens modelessly as an independent window so `MainWindow` stays responsive for browsing logs or creating new tasks while sync jobs run.
- Independent dual-pane selective sync & destination directory picker (`SelectiveTreeDialog`):
  - Completely separates Left and Right trees (removed merged single-tree `"所在端"` view).
  - Adapts pane roles to sync strategy: Left→Right checks source on the left and selects/creates destination directory on the right (with `上级目录` and `新建文件夹…` via `SyncEndpoint.ensure_dir`); Right→Left swaps roles; `bidirectional_merge` displays two independent checkable trees with cross-mirroring.
  - Added framed tri-state `全选（当前端全部内容）` checkbox bar inside the tree container, and automatically updates target path/kind back into `TaskEditorDialog` and `DiffSyncDialog`.
- Initial project scaffold with `uv`, Python 3.12, `PySide6`, `pydantic`, `fastapi`, `uvicorn`, `httpx`, `send2trash`, `pytest`, and `ruff`.
- Core sync engine (`src/syncpulse/core/`):
  - Data models with Pydantic v2 and Windows bare drive normalization (`D:` -> `D:\`).
  - Iterative local/SMB scanner supporting drives, directories, and single files with drive system ignores and symlink skipping.
  - `SyncEndpoint` abstraction with `LocalEndpoint` and streaming `LanPeerEndpoint`.
  - Diff engine supporting `smart` (size/mtime + lazy SHA-256), `hash`, and `size_mtime` comparison modes.
  - Strategy engine supporting `mirror_left`, `mirror_right`, `bidirectional_merge`, `skip_all`, plus per-item and per-folder overrides.
  - Safe executor with top-down mkdir, streaming chunk copy with atomic temp replace & mtime preservation, bottom-up delete, and cancel support.
  - Background interval `TaskScheduler`.
- LAN peer service (`src/syncpulse/lan/`):
  - FastAPI `/api/v1` endpoints with constant-time `X-SyncPulse-Token` authentication and streaming upload/download.
  - UDP broadcast discovery beacon (port `18766`, never broadcasts PIN).
- Versioned local persistence (`src/syncpulse/storage/`):
  - Atomic JSON stores for `settings.json`, `tasks.json`, and bounded `history.json` (last 500 entries).
- PySide6 desktop GUI (`src/syncpulse/ui/`):
  - Modern light-slate home screen with multi-task cards, LAN devices panel, sync history log, and settings page.
  - Task editor with local/SMB/LAN endpoint pickers and remote peer browser dialog.
  - Interactive diff & sync workbench with one-click direction presets, filtering, per-file dropdown overrides, folder right-click batch overrides, confirmation prompt, and live progress.
- Open-source and long-term context documentation (`PROJECT_CONTEXT.md`, `AGENTS.md`, `CONTRIBUTING.md`, `LICENSE`, `docs/DEV_LOG.md`, `docs/`), one-click launchers (`启动SyncPulse.bat`, `scripts/launch.ps1`), UI screenshot QA script (`scripts/capture_ui_screenshots.py` + `docs/screenshots/`), packaging script (`scripts/build_exe.ps1`), and automated test suite.
- Backup-only sync strategies (`backup_left_to_right` and `backup_right_to_left`):
  - Copy new/modified items from source to destination while strictly skipping destination-only items (never delete).
  - Placed at the top of `TaskEditorDialog`, distinguished with green badges on `TaskCard`, and added to `DiffSyncDialog` strategy toolbar and folder right-click menu.
- Concurrent file copy pool & rigorous content-identical move/rename sync:
  - Added bounded `ThreadPoolExecutor(max_workers=4)` in `core/executor.py` with lock-protected progress/operations/error tracking and `httpx.Limits(max_connections=16, max_keepalive_connections=8)` in `LanPeerEndpoint`.
  - Added strict 1-to-1 non-empty SHA-256 move detection in `core/diff_engine.py` (never pairs 0-byte or duplicate-hash files) with lightweight baseline hints in `sync_state.json`.
  - Added backward-compatible `POST /api/v1/move` (`lan/protocol.py`, `lan/server.py`, `core/endpoints.py`) for zero-retransfer in-place moves (rejects traversal `400`, collisions `409`, supports Windows case-only renames, falls back cleanly on older peers).
  - Added `MoveResolutionDialog` in `DiffSyncDialog` prompting the user to confirm which side's path is authoritative whenever moved files are detected, plus `08_move_resolution.png`.
- Persistent detailed sync records (`history.json` survives restarts with backward-compatible `schema_version = 1`):
  - Added `SyncOperationRecord` (`MAX_RECORDED_OPERATIONS = 2000`) and additive fields on `SyncResult` / `SyncHistoryEntry` (`left_label`, `right_label`, `selected_paths`, `trigger`, `operations`, `operations_truncated`) without storing PINs.
  - Hardened `TaskStore` with per-item validation, `.corrupt.<timestamp>` backup on malformed JSON, `record_sync_failure()`, and UTF-8-SIG `export_history_csv()`.
  - Added `SyncRecordDetailDialog`, task card `记录` shortcut, upgraded `同步记录` page (storage path hint, task/status/keyword filtering, detail view, open folder, CSV export), fixed stale `self.task` overwrite in `DiffSyncDialog`, and logged scheduled failures.
- Selective drive/directory sync (`selected_paths` with backward-compatible default `[]`):
  - Engine (`core/models.py`, `core/scanner.py`, `core/endpoints.py`, `core/diff_engine.py`) and LAN `/api/v1/scan` scan and sync only checked subtrees/files, leaving unchecked items untouched and un-deleted.
  - Added lazy-loading tri-state checkable tree dialog (`SelectiveTreeDialog`) supporting local, SMB, and LAN peers, integrated into `TaskEditorDialog` (with whole-drive safety guard), `TaskCard` badge, `DiffSyncDialog` (`调整勾选…`), and scheduled sync runner.
  - Added unit, execution, LAN loopback, and offscreen UI tests plus `docs/screenshots/05_selective_tree.png`.
- Fixed startup crash under `pythonw.exe` / PyInstaller `--windowed` builds where `sys.stdout` is `None`: passed `log_config=None` to `uvicorn.Config` in `src/syncpulse/lan/server.py`.
- Visual QA fixes: TaskCard long-path wrap/overflow protection, removed inline container stylesheet overriding `PrimaryButton`, replaced missing `⇄/↔` glyphs with `←→`, widened diff action column header to `168px`, and fixed home LAN badge vertical stretching.

"""Interactive diff preview and sync execution workbench dialog."""

from __future__ import annotations

import logging
import threading
from pathlib import PurePosixPath

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from syncpulse.core.diff_engine import (
    apply_strategy,
    compare_endpoints,
    override_folder_strategy,
    override_item_action,
    should_scan_destination_full,
    summarize_plan,
)
from syncpulse.core.endpoints import create_endpoint
from syncpulse.core.executor import execute_diff_items
from syncpulse.core.models import (
    SINGLE_FILE_KEY,
    DiffAction,
    DiffItem,
    StrategyChoice,
    SyncOperationRecord,
    SyncProgress,
    SyncResult,
    SyncTask,
    utc_now_iso,
)
from syncpulse.storage.task_store import TaskStore
from syncpulse.ui.theme import (
    ACTION_LABELS,
    DELETE_POLICY_LABELS,
    STATUS_LABELS,
    format_bytes,
    format_timestamp,
)
from syncpulse.ui.widgets.move_resolution_dialog import MoveResolutionDialog
from syncpulse.ui.widgets.selective_tree_dialog import SelectiveTreeDialog

logger = logging.getLogger(__name__)


class _ScanWorker(QThread):
    finished_scan = Signal(list, list)
    failed_scan = Signal(str)

    def __init__(self, task: SyncTask, cancel_event: threading.Event, baseline_paths: set[str]) -> None:
        super().__init__()
        self._task = task
        self._cancel_event = cancel_event
        self._baseline_paths = baseline_paths

    def run(self) -> None:
        left_ep = create_endpoint(self._task.left)
        right_ep = create_endpoint(self._task.right)
        try:
            items, warnings = compare_endpoints(
                left_ep=left_ep,
                right_ep=right_ep,
                ignore_patterns=self._task.ignore_patterns,
                compare_mode=self._task.compare_mode,
                strategy=self._task.default_strategy,
                cancel_event=self._cancel_event,
                selected_paths=self._task.selected_paths or None,
                baseline_paths=self._baseline_paths,
                scan_destination_full=should_scan_destination_full(
                    self._task.left,
                    self._task.right,
                    self._task.default_strategy,
                    self._task.selected_paths or None,
                ),
            )
            self.finished_scan.emit(items, warnings)
        except Exception as exc:
            self.failed_scan.emit(str(exc))
        finally:
            left_ep.close()
            right_ep.close()


class _ExecuteWorker(QThread):
    progress = Signal(object)
    finished_exec = Signal(object)
    failed_exec = Signal(str)

    def __init__(
        self, task: SyncTask, items: list[DiffItem], cancel_event: threading.Event
    ) -> None:
        super().__init__()
        self._task = task
        self._items = [item.model_copy(deep=True) for item in items]
        self._cancel_event = cancel_event

    def run(self) -> None:
        left_ep = create_endpoint(self._task.left)
        right_ep = create_endpoint(self._task.right)
        try:
            result = execute_diff_items(
                task=self._task,
                left_ep=left_ep,
                right_ep=right_ep,
                items=self._items,
                progress_cb=lambda prog: self.progress.emit(prog),
                cancel_event=self._cancel_event,
            )
            self.finished_exec.emit(result)
        except Exception as exc:
            self.failed_exec.emit(str(exc))
        finally:
            left_ep.close()
            right_ep.close()


class _FastMirrorWorker(QThread):
    """Run metadata-only fast comparison and immediate mirror execution in one pass."""

    fast_plan_ready = Signal(list, list)
    progress = Signal(object)
    finished_exec = Signal(object)
    failed_exec = Signal(str)

    def __init__(self, task: SyncTask, cancel_event: threading.Event) -> None:
        super().__init__()
        self._task = task
        self._cancel_event = cancel_event

    def run(self) -> None:
        left_ep = create_endpoint(self._task.left)
        right_ep = create_endpoint(self._task.right)
        try:
            self.progress.emit(SyncProgress(phase="快速比对元数据（大小与时间）"))
            items, warnings = compare_endpoints(
                left_ep=left_ep,
                right_ep=right_ep,
                ignore_patterns=self._task.ignore_patterns,
                compare_mode="size_mtime",
                strategy=self._task.default_strategy,
                cancel_event=self._cancel_event,
                selected_paths=self._task.selected_paths or None,
                detect_moves=False,
                scan_destination_full=should_scan_destination_full(
                    self._task.left,
                    self._task.right,
                    self._task.default_strategy,
                    self._task.selected_paths or None,
                ),
            )
            self.fast_plan_ready.emit(items, warnings)
            if self._cancel_event.is_set():
                now = utc_now_iso()
                self.finished_exec.emit(
                    SyncResult(
                        task_id=self._task.id,
                        started_at=now,
                        finished_at=now,
                        success=False,
                        cancelled=True,
                        notes=["同步任务已被用户取消"],
                    )
                )
                return
            result = execute_diff_items(
                task=self._task,
                left_ep=left_ep,
                right_ep=right_ep,
                items=items,
                progress_cb=lambda prog: self.progress.emit(prog),
                cancel_event=self._cancel_event,
            )
            self.finished_exec.emit(result)
        except Exception as exc:
            self.failed_exec.emit(str(exc))
        finally:
            left_ep.close()
            right_ep.close()


class DiffSyncDialog(QDialog):
    """Compare both sides, let user pick which side wins globally or per item/folder, and sync."""

    sync_completed = Signal(object)
    window_closed = Signal()

    def __init__(
        self,
        task: SyncTask,
        task_store: TaskStore,
        auto_scan: bool = True,
        prompt_on_moves: bool = True,
        fast_direct_mirror: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        if parent is None:
            self.setWindowFlags(
                Qt.WindowType.Window
                | Qt.WindowType.WindowTitleHint
                | Qt.WindowType.WindowSystemMenuHint
                | Qt.WindowType.WindowMinimizeButtonHint
                | Qt.WindowType.WindowMaximizeButtonHint
                | Qt.WindowType.WindowCloseButtonHint
            )
            self.setWindowModality(Qt.WindowModality.NonModal)
            self.setModal(False)
        self.task = task
        self.task_store = task_store
        self._prompt_on_moves = prompt_on_moves
        self._fast_direct_mirror = fast_direct_mirror
        self._view_mode: str = "diff"
        self._last_result: SyncResult | None = None
        self._items: list[DiffItem] = []
        self._visible_items: list[DiffItem] = []
        self._warnings: list[str] = []
        self._cancel_event = threading.Event()
        self._scan_worker: _ScanWorker | None = None
        self._exec_worker: _ExecuteWorker | None = None
        self._fast_worker: _FastMirrorWorker | None = None

        prefix = "直接镜像同步" if fast_direct_mirror else "差异对比与同步"
        self.setWindowTitle(f"{prefix} — {task.name}")
        self.resize(1120, 740)
        self._build_ui()

        if fast_direct_mirror:
            self.start_fast_mirror()
        elif auto_scan:
            self.start_scan()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # Endpoint summary header
        hdr = QFrame()
        hdr.setObjectName("Card")
        hdr_layout = QHBoxLayout(hdr)
        hdr_layout.setContentsMargins(14, 10, 14, 10)
        self.left_info = QLabel(f"<b>左侧：</b>{self.task.left.display_label()}")
        self.left_info.setWordWrap(True)
        arrow = QLabel("  ←→  ")
        arrow.setStyleSheet("color: #2563EB; font-weight: 700; font-size: 15px;")
        self.right_info = QLabel(f"<b>右侧：</b>{self.task.right.display_label()}")
        self.right_info.setWordWrap(True)
        self.scope_badge = QLabel("")
        self.scope_badge.setObjectName("BadgeSlate")
        self.scope_badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.btn_adjust_selection = QPushButton("调整勾选/目录…")
        self.btn_adjust_selection.clicked.connect(self._open_selection_dialog)
        is_single_file = (
            self.task.left.target_kind == "file" and self.task.right.target_kind == "file"
        )
        self.btn_adjust_selection.setVisible(not is_single_file)

        self.btn_rescan = QPushButton("重新扫描")
        self.btn_rescan.clicked.connect(self.start_scan)
        hdr_layout.addWidget(self.left_info, 1)
        hdr_layout.addWidget(arrow)
        hdr_layout.addWidget(self.right_info, 1)
        hdr_layout.addWidget(self.scope_badge, alignment=Qt.AlignmentFlag.AlignVCenter)
        hdr_layout.addWidget(self.btn_adjust_selection)
        hdr_layout.addWidget(self.btn_rescan)
        layout.addWidget(hdr)
        self._update_scope_badge()

        # Strategy preset toolbar
        strat_bar = QFrame()
        strat_bar.setObjectName("SubCard")
        strat_layout = QHBoxLayout(strat_bar)
        strat_layout.setContentsMargins(12, 8, 12, 8)
        strat_layout.setSpacing(6)
        strat_layout.addWidget(QLabel("<b>策略：</b>"))

        self.btn_backup_lr = QPushButton("仅备份 (左→右)")
        self.btn_backup_lr.setToolTip("只将左侧新增/更新的文件复制到右侧，绝不删除右侧独有文件")
        self.btn_backup_lr.clicked.connect(lambda: self._apply_global_strategy("backup_left_to_right"))
        self.btn_backup_rl = QPushButton("仅备份 (右→左)")
        self.btn_backup_rl.setToolTip("只将右侧新增/更新的文件复制到左侧，绝不删除左侧独有文件")
        self.btn_backup_rl.clicked.connect(lambda: self._apply_global_strategy("backup_right_to_left"))
        self.btn_mirror_left = QPushButton("镜像 (左→右)")
        self.btn_mirror_left.setToolTip("以左边为准完全对齐，会删除右侧独有文件")
        self.btn_mirror_left.clicked.connect(lambda: self._apply_global_strategy("mirror_left"))
        self.btn_mirror_right = QPushButton("镜像 (右→左)")
        self.btn_mirror_right.setToolTip("以右边为准完全对齐，会删除左侧独有文件")
        self.btn_mirror_right.clicked.connect(lambda: self._apply_global_strategy("mirror_right"))
        self.btn_merge = QPushButton("双向合并")
        self.btn_merge.setToolTip("各自独有互相补齐，修改过的文件保留较新版本")
        self.btn_merge.clicked.connect(lambda: self._apply_global_strategy("bidirectional_merge"))
        self.btn_skip_all = QPushButton("全部跳过")
        self.btn_skip_all.clicked.connect(lambda: self._apply_global_strategy("skip_all"))
        self.btn_resolve_moves = QPushButton("位置移动确认…")
        self.btn_resolve_moves.setEnabled(False)
        self.btn_resolve_moves.clicked.connect(self._open_move_resolution_dialog)
        self.btn_folder_batch = QPushButton("目录批量…")
        self.btn_folder_batch.clicked.connect(self._show_folder_batch_menu)

        strat_layout.addWidget(self.btn_backup_lr)
        strat_layout.addWidget(self.btn_backup_rl)
        strat_layout.addWidget(self.btn_mirror_left)
        strat_layout.addWidget(self.btn_mirror_right)
        strat_layout.addWidget(self.btn_merge)
        strat_layout.addWidget(self.btn_skip_all)
        strat_layout.addStretch()
        strat_layout.addWidget(self.btn_resolve_moves)
        strat_layout.addWidget(self.btn_folder_batch)
        layout.addWidget(strat_bar)

        # Stats pills + filters
        filter_row = QHBoxLayout()
        self.stats_label = QLabel("准备就绪")
        self.stats_label.setStyleSheet("color: #334155; font-weight: 500;")
        filter_row.addWidget(self.stats_label, 1)

        self.diff_only_check = QCheckBox("仅看差异项")
        self.diff_only_check.setChecked(True)
        self.diff_only_check.toggled.connect(self._refresh_table)

        self.status_filter = QComboBox()
        self.status_filter.addItem("全部状态", "all")
        for key in (
            "left_only",
            "right_only",
            "modified_left_newer",
            "modified_right_newer",
            "modified_conflict",
            "moved",
            "identical",
        ):
            self.status_filter.addItem(STATUS_LABELS[key], key)
        self.status_filter.currentIndexChanged.connect(self._refresh_table)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("筛选路径关键词…")
        self.search_edit.setMaximumWidth(220)
        self.search_edit.textChanged.connect(self._refresh_table)

        filter_row.addWidget(self.diff_only_check)
        filter_row.addWidget(self.status_filter)
        filter_row.addWidget(self.search_edit)
        layout.addLayout(filter_row)

        # Post-sync result filter bar (shown after sync finishes to inspect synced/deleted items)
        self.result_filter_bar = QFrame()
        self.result_filter_bar.setObjectName("SubCard")
        rf_layout = QHBoxLayout(self.result_filter_bar)
        rf_layout.setContentsMargins(12, 6, 12, 6)
        rf_layout.setSpacing(8)
        rf_title = QLabel("<b>本次同步执行明细：</b>")
        self.result_filter_combo = QComboBox()
        self.result_filter_combo.setMinimumWidth(190)
        self.result_filter_combo.addItem("全部执行记录", "all")
        self.result_filter_combo.addItem("已同步 / 复制", "copied")
        self.result_filter_combo.addItem("已删除", "deleted")
        self.result_filter_combo.addItem("已原地移动", "moved")
        self.result_filter_combo.addItem("失败 / 异常", "failed")
        self.result_filter_combo.currentIndexChanged.connect(self._refresh_result_table)

        self.result_search_edit = QLineEdit()
        self.result_search_edit.setPlaceholderText("搜索已同步或已删除的文件路径…")
        self.result_search_edit.textChanged.connect(self._refresh_result_table)

        self.result_count_label = QLabel("")
        self.result_count_label.setObjectName("PageSubtitle")

        rf_layout.addWidget(rf_title)
        rf_layout.addWidget(self.result_filter_combo)
        rf_layout.addWidget(self.result_search_edit, 1)
        rf_layout.addWidget(self.result_count_label)
        self.result_filter_bar.setVisible(False)
        layout.addWidget(self.result_filter_bar)

        # Warnings banner (hidden when empty)
        self.warning_frame = QFrame()
        self.warning_frame.setObjectName("WarningBanner")
        warn_layout = QHBoxLayout(self.warning_frame)
        warn_layout.setContentsMargins(12, 6, 12, 6)
        self.warning_label = QLabel("")
        self.warning_label.setStyleSheet("color: #92400E;")
        self.warning_label.setWordWrap(True)
        warn_layout.addWidget(self.warning_label)
        self.warning_frame.setVisible(False)
        layout.addWidget(self.warning_frame)

        # Main diff table
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            ["相对路径", "左侧信息", "同步操作（可改选）", "右侧信息", "差异状态"]
        )
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._on_context_menu)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(2, 168)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.table, 1)

        # Non-blocking completion/error banner (used by fast direct mirror mode)
        self.result_banner = QFrame()
        self.result_banner.setObjectName("SubCard")
        rb_layout = QHBoxLayout(self.result_banner)
        rb_layout.setContentsMargins(12, 8, 12, 8)
        self.result_banner_label = QLabel("")
        self.result_banner_label.setWordWrap(True)
        rb_layout.addWidget(self.result_banner_label, 1)
        self.result_banner.setVisible(False)
        layout.addWidget(self.result_banner)

        # Progress bar & status
        prog_row = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_label = QLabel("")
        self.progress_label.setStyleSheet("color: #475569; font-size: 12px;")
        prog_row.addWidget(self.progress_bar, 1)
        prog_row.addWidget(self.progress_label, 1)
        layout.addLayout(prog_row)

        # Bottom action bar
        bottom = QHBoxLayout()
        self.plan_label = QLabel("待执行：无")
        self.plan_label.setStyleSheet("font-weight: 600; color: #0F172A;")
        bottom.addWidget(self.plan_label, 1)

        self.btn_cancel_op = QPushButton("取消操作")
        self.btn_cancel_op.setEnabled(False)
        self.btn_cancel_op.clicked.connect(self._cancel_active_operation)

        self.btn_execute = QPushButton("开始执行同步")
        self.btn_execute.setObjectName("SuccessButton")
        self.btn_execute.setEnabled(False)
        self.btn_execute.clicked.connect(self._on_execute_clicked)

        self.btn_close = QPushButton("关闭")
        self.btn_close.clicked.connect(self.close)

        bottom.addWidget(self.btn_cancel_op)
        bottom.addWidget(self.btn_execute)
        bottom.addWidget(self.btn_close)
        layout.addLayout(bottom)

    def _update_scope_badge(self) -> None:
        if self.task.selected_paths:
            self.scope_badge.setText(f"仅勾选 {len(self.task.selected_paths)} 项")
            self.scope_badge.setObjectName("BadgeGreen")
            self.scope_badge.setToolTip("仅同步以下已勾选项：\n" + "\n".join(self.task.selected_paths))
        elif self.task.left.target_kind == "file" and self.task.right.target_kind == "file":
            self.scope_badge.setText("单文件")
            self.scope_badge.setObjectName("BadgeSlate")
            self.scope_badge.setToolTip("")
        else:
            self.scope_badge.setText("全部内容")
            self.scope_badge.setObjectName("BadgeSlate")
            self.scope_badge.setToolTip("同步根路径下的全部内容")
        self.scope_badge.style().unpolish(self.scope_badge)
        self.scope_badge.style().polish(self.scope_badge)

    def _open_selection_dialog(self) -> None:
        dlg = SelectiveTreeDialog(
            left_cfg=self.task.left,
            right_cfg=self.task.right,
            initial_selected=self.task.selected_paths,
            strategy=self.task.default_strategy,
            parent=self,
        )
        if dlg.exec() == SelectiveTreeDialog.DialogCode.Accepted:
            self.task.selected_paths = dlg.selected_paths
            if dlg.left_target_path:
                self.task.left.path = dlg.left_target_path
                self.task.left.target_kind = dlg.left_target_kind
            if dlg.right_target_path:
                self.task.right.path = dlg.right_target_path
                self.task.right.target_kind = dlg.right_target_kind
            self.left_info.setText(f"<b>左侧：</b>{self.task.left.display_label()}")
            self.right_info.setText(f"<b>右侧：</b>{self.task.right.display_label()}")
            self.task_store.upsert_task(self.task)
            self._update_scope_badge()
            self.start_scan()

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.btn_rescan.setEnabled(not busy)
        self.btn_adjust_selection.setEnabled(not busy)
        self.btn_backup_lr.setEnabled(not busy)
        self.btn_backup_rl.setEnabled(not busy)
        self.btn_mirror_left.setEnabled(not busy)
        self.btn_mirror_right.setEnabled(not busy)
        self.btn_merge.setEnabled(not busy)
        self.btn_skip_all.setEnabled(not busy)
        self.btn_folder_batch.setEnabled(not busy)
        has_moves = any(i.status == "moved" for i in self._items)
        self.btn_resolve_moves.setEnabled(not busy and has_moves)
        self.btn_execute.setEnabled(not busy and bool(self._items))
        self.btn_cancel_op.setEnabled(busy)
        if busy:
            self.progress_label.setText(text)
        self._update_plan_summary()

    def is_busy(self) -> bool:
        return (
            (self._scan_worker is not None and self._scan_worker.isRunning())
            or (self._exec_worker is not None and self._exec_worker.isRunning())
            or (self._fast_worker is not None and self._fast_worker.isRunning())
        )

    def _show_result_banner(self, text: str, level: str = "info") -> None:
        if level == "success":
            bg, border, fg = "#F0FDF4", "#86EFAC", "#166534"
        elif level == "warning":
            bg, border, fg = "#FFFBEB", "#FCD34D", "#92400E"
        elif level == "error":
            bg, border, fg = "#FEF2F2", "#FCA5A5", "#991B1B"
        else:
            bg, border, fg = "#F8FAFC", "#CBD5E1", "#334155"
        self.result_banner.setStyleSheet(
            f"QFrame#SubCard {{ background-color: {bg}; border: 1px solid {border}; border-radius: 8px; }}"
        )
        self.result_banner_label.setStyleSheet(f"color: {fg}; font-weight: 500;")
        self.result_banner_label.setText(text)
        self.result_banner.setVisible(True)

    def start_fast_mirror(self) -> None:
        if self.is_busy():
            return
        self._cancel_event.clear()
        self.result_banner.setVisible(False)
        self.progress_bar.setRange(0, 0)
        self._set_busy(True, "快速比对元数据中（仅检查大小与修改时间，跳过哈希）…")

        worker = _FastMirrorWorker(self.task, self._cancel_event)
        worker.fast_plan_ready.connect(self._on_fast_plan_ready)
        worker.progress.connect(self._on_exec_progress)
        worker.finished_exec.connect(self._on_fast_mirror_finished)
        worker.failed_exec.connect(self._on_fast_mirror_failed)
        self._fast_worker = worker
        worker.start()

    def _on_fast_plan_ready(self, items: list[DiffItem], warnings: list[str]) -> None:
        self._items = items
        self._warnings = warnings
        if warnings:
            shown = warnings[:3]
            extra = f"（另有 {len(warnings) - 3} 条）" if len(warnings) > 3 else ""
            self.warning_label.setText(f"扫描警告：{'; '.join(shown)}{extra}")
            self.warning_frame.setVisible(True)
        else:
            self.warning_frame.setVisible(False)
        self._update_plan_summary()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_label.setText("快速比对完成，正在执行镜像同步…")

    def _restore_diff_table_mode(self) -> None:
        self._view_mode = "diff"
        self.result_filter_bar.setVisible(False)
        self.diff_only_check.setVisible(True)
        self.status_filter.setVisible(True)
        self.search_edit.setVisible(True)
        self.table.clearContents()
        self.table.setRowCount(0)
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(
            ["相对路径", "左侧信息", "同步操作（可改选）", "右侧信息", "差异状态"]
        )
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(2, 168)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)

    def _show_execution_results(self, result: SyncResult) -> None:
        """Display exact synced, moved, deleted, and failed operations in the main table."""
        self._view_mode = "result"
        self._last_result = result
        self.diff_only_check.setVisible(False)
        self.status_filter.setVisible(False)
        self.search_edit.setVisible(False)
        self.result_filter_bar.setVisible(True)

        ops = result.operations
        copied_n = sum(1 for o in ops if o.action in ("copy_left_to_right", "copy_right_to_left"))
        deleted_n = sum(1 for o in ops if o.action in ("delete_left", "delete_right"))
        moved_n = sum(
            1 for o in ops if o.action in ("move_right_to_left_path", "move_left_to_right_path")
        )
        failed_n = sum(1 for o in ops if not o.success)

        self.result_filter_combo.blockSignals(True)
        self.result_filter_combo.clear()
        self.result_filter_combo.addItem(f"全部执行记录 ({len(ops)})", "all")
        self.result_filter_combo.addItem(f"已同步 / 复制 ({copied_n})", "copied")
        self.result_filter_combo.addItem(f"已删除 ({deleted_n})", "deleted")
        if moved_n:
            self.result_filter_combo.addItem(f"已原地移动 ({moved_n})", "moved")
        self.result_filter_combo.addItem(f"失败 / 异常 ({failed_n})", "failed")
        self.result_filter_combo.setCurrentIndex(0)
        self.result_filter_combo.blockSignals(False)
        self._refresh_result_table()

    def _refresh_result_table(self) -> None:
        if self._view_mode != "result" or self._last_result is None:
            return
        cat = str(self.result_filter_combo.currentData() or "all")
        kw = self.result_search_edit.text().strip().lower()

        filtered: list[SyncOperationRecord] = []
        for op in self._last_result.operations:
            if cat == "copied" and op.action not in ("copy_left_to_right", "copy_right_to_left"):
                continue
            if cat == "deleted" and op.action not in ("delete_left", "delete_right"):
                continue
            if cat == "moved" and op.action not in (
                "move_right_to_left_path",
                "move_left_to_right_path",
            ):
                continue
            if cat == "failed" and op.success:
                continue
            if kw and kw not in op.display_name.lower() and kw not in op.detail.lower():
                continue
            filtered.append(op)

        self.table.clearContents()
        self.table.setRowCount(0)
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(
            ["相对路径", "执行操作", "大小", "执行结果", "详情 / 说明"]
        )
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)

        self.table.setRowCount(len(filtered))
        for row, op in enumerate(filtered):
            path_text = f"[目录] {op.display_name}" if op.is_dir else op.display_name
            p_item = QTableWidgetItem(path_text)
            p_item.setToolTip(op.display_name)
            self.table.setItem(row, 0, p_item)

            act_item = QTableWidgetItem(ACTION_LABELS.get(op.action, op.action))
            if op.action in ("delete_left", "delete_right"):
                act_item.setForeground(QColor("#DC2626"))
            elif op.action in ("move_right_to_left_path", "move_left_to_right_path"):
                act_item.setForeground(QColor("#7C3AED"))
            else:
                act_item.setForeground(QColor("#2563EB"))
            self.table.setItem(row, 1, act_item)

            size_text = "目录" if op.is_dir else format_bytes(op.size)
            s_item = QTableWidgetItem(size_text)
            s_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(row, 2, s_item)

            res_item = QTableWidgetItem("成功" if op.success else "失败")
            res_item.setForeground(QColor("#15803D" if op.success else "#DC2626"))
            self.table.setItem(row, 3, res_item)

            d_item = QTableWidgetItem(op.detail or "—")
            d_item.setToolTip(op.detail or "")
            if not op.success:
                d_item.setForeground(QColor("#B91C1C"))
            self.table.setItem(row, 4, d_item)

        trunc_note = "（仅展示前 2,000 条明细）" if self._last_result.operations_truncated else ""
        self.result_count_label.setText(f"显示 {len(filtered)} 项{trunc_note}")

    def _on_fast_mirror_finished(self, result: SyncResult) -> None:
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100 if result.success else self.progress_bar.value())
        self.progress_label.setText(result.summary_text())
        self.task_store.record_sync_result(self.task, result, trigger="manual")
        latest = self.task_store.get_task(self.task.id)
        if latest is not None:
            self.task = latest
        self._set_busy(False)
        self._show_execution_results(result)
        self.sync_completed.emit(result)

        lines = [result.summary_text()]
        if result.operations_truncated:
            lines.append("明细列表展示前 2,000 条（完整统计见上方汇总，已自动保存至「同步记录」）。")
        if result.notes:
            lines.append("备注：" + "；".join(result.notes[:3]))
        if result.errors:
            lines.append("错误：" + "；".join(result.errors[:3]))
            level = "warning"
        elif result.cancelled:
            level = "info"
        else:
            level = "success"
        lines.append("上方列表已展示本次同步与删除明细；如需重新核对差异，可点击右上角「重新扫描」。")
        self._show_result_banner("\n".join(lines), level=level)

    def _on_fast_mirror_failed(self, error: str) -> None:
        logger.error("直接镜像同步失败 | 任务=%s | 错误=%s", self.task.name, error)
        self.progress_bar.setRange(0, 100)
        self.progress_label.setText("直接镜像同步失败")
        self.task_store.record_sync_failure(self.task, error, trigger="manual")
        latest = self.task_store.get_task(self.task.id)
        if latest is not None:
            self.task = latest
        self._set_busy(False)
        self.sync_completed.emit(None)
        self._show_result_banner(f"直接镜像同步异常：{error}", level="error")

    def start_scan(self) -> None:
        if self.is_busy():
            return
        self._cancel_event.clear()
        self._restore_diff_table_mode()
        self.result_banner.setVisible(False)
        self.progress_bar.setRange(0, 0)
        self._set_busy(True, "正在扫描并对比双端数据…")

        baseline = self.task_store.get_task_baseline(self.task.id)
        worker = _ScanWorker(self.task, self._cancel_event, baseline)
        worker.finished_scan.connect(self._on_scan_finished)
        worker.failed_scan.connect(self._on_scan_failed)
        self._scan_worker = worker
        worker.start()

    def _on_scan_finished(self, items: list[DiffItem], warnings: list[str]) -> None:
        self._items = items
        self._warnings = warnings
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_label.setText(f"扫描完成，共 {len(items)} 个条目")

        if warnings:
            shown = warnings[:3]
            extra = f"（另有 {len(warnings) - 3} 条）" if len(warnings) > 3 else ""
            self.warning_label.setText(f"扫描警告：{'; '.join(shown)}{extra}")
            self.warning_frame.setVisible(True)
        else:
            self.warning_frame.setVisible(False)

        self._set_busy(False)
        self._refresh_table()

        # Persist a clean verified baseline whenever both sides are completely identical
        if items and all(i.status == "identical" for i in items) and not self.task.selected_paths:
            self.task_store.save_task_baseline(
                self.task.id, [i.rel_path for i in items if not i.is_dir]
            )

        # Always ask the user explicitly when moved/renamed files are detected
        moved_items = [i for i in items if i.status == "moved"]
        if moved_items and self._prompt_on_moves and self.isVisible():
            self._open_move_resolution_dialog()

    def _open_move_resolution_dialog(self) -> None:
        moved_items = [i for i in self._items if i.status == "moved"]
        if not moved_items:
            return
        dlg = MoveResolutionDialog(
            moved_items=moved_items,
            left_label=self.task.left.display_label(),
            right_label=self.task.right.display_label(),
            parent=self,
        )
        if dlg.exec() == MoveResolutionDialog.DialogCode.Accepted:
            for rel_path, action in dlg.chosen_actions.items():
                override_item_action(self._items, rel_path, action)
            self._refresh_table()

    def _on_scan_failed(self, error: str) -> None:
        logger.error("扫描对比失败 | 任务=%s | 错误=%s", self.task.name, error)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_label.setText("扫描失败")
        self._set_busy(False)
        QMessageBox.critical(self, "扫描失败", f"无法完成对比：{error}")

    def _apply_global_strategy(self, strategy: StrategyChoice) -> None:
        if self._view_mode != "diff" or not self._items:
            return
        apply_strategy(self._items, strategy)
        self._refresh_table()

    def load_items_for_test(self, items: list[DiffItem], warnings: list[str] | None = None) -> None:
        """Populate diff items directly (used for unit/UI smoke tests)."""
        self._restore_diff_table_mode()
        self._items = items
        self._warnings = warnings or []
        self._set_busy(False)
        self._refresh_table()

        # Persist a clean verified baseline whenever both sides are completely identical
        if items and all(i.status == "identical" for i in items) and not self.task.selected_paths:
            self.task_store.save_task_baseline(
                self.task.id, [i.rel_path for i in items if not i.is_dir]
            )

        # Always ask the user explicitly when moved/renamed files are detected
        moved_items = [i for i in items if i.status == "moved"]
        if moved_items and self._prompt_on_moves and self.isVisible():
            self._open_move_resolution_dialog()

    def _open_move_resolution_dialog(self) -> None:
        moved_items = [i for i in self._items if i.status == "moved"]
        if not moved_items:
            return
        dlg = MoveResolutionDialog(
            moved_items=moved_items,
            left_label=self.task.left.display_label(),
            right_label=self.task.right.display_label(),
            parent=self,
        )
        if dlg.exec() == MoveResolutionDialog.DialogCode.Accepted:
            for rel_path, action in dlg.chosen_actions.items():
                override_item_action(self._items, rel_path, action)
            self._refresh_table()

    def _entry_info_text(self, entry) -> str:
        if entry is None:
            return "—"
        if entry.is_dir:
            return f"目录 · {format_timestamp(entry.mtime)}"
        return f"{format_bytes(entry.size)} · {format_timestamp(entry.mtime)}"

    def _status_color(self, status: str) -> QColor:
        palette = {
            "left_only": QColor("#1D4ED8"),
            "right_only": QColor("#15803D"),
            "modified_left_newer": QColor("#B45309"),
            "modified_right_newer": QColor("#0E7490"),
            "modified_conflict": QColor("#B91C1C"),
            "moved": QColor("#7C3AED"),
            "identical": QColor("#64748B"),
        }
        return palette.get(status, QColor("#1E293B"))

    def _refresh_table(self) -> None:
        diff_only = self.diff_only_check.isChecked()
        selected_status = self.status_filter.currentData()
        keyword = self.search_edit.text().strip().lower()

        filtered: list[DiffItem] = []
        for item in self._items:
            if diff_only and item.status == "identical":
                continue
            if selected_status != "all" and item.status != selected_status:
                continue
            if keyword and keyword not in item.display_name.lower():
                continue
            filtered.append(item)

        self._visible_items = filtered
        self.table.setRowCount(len(filtered))

        for row, item in enumerate(filtered):
            prefix = "[目录] " if item.is_dir else ""
            path_item = QTableWidgetItem(f"{prefix}{item.display_name}")
            path_item.setToolTip(item.reason or item.display_name)
            self.table.setItem(row, 0, path_item)

            left_item = QTableWidgetItem(self._entry_info_text(item.left_entry))
            left_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(row, 1, left_item)

            combo = QComboBox()
            action_choices = (
                ("move_right_to_left_path", "move_left_to_right_path", "skip")
                if item.status == "moved"
                else (
                    "copy_left_to_right",
                    "copy_right_to_left",
                    "delete_right",
                    "delete_left",
                    "skip",
                )
            )
            for action_key in action_choices:
                combo.addItem(ACTION_LABELS[action_key], action_key)
            idx = combo.findData(item.action)
            if idx >= 0:
                combo.setCurrentIndex(idx)
            rel_path = item.rel_path
            combo.currentIndexChanged.connect(
                lambda _idx, rp=rel_path, cb=combo: self._on_row_action_changed(rp, cb)
            )
            self.table.setCellWidget(row, 2, combo)

            right_item = QTableWidgetItem(self._entry_info_text(item.right_entry))
            right_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(row, 3, right_item)

            status_item = QTableWidgetItem(STATUS_LABELS.get(item.status, item.status))
            status_item.setForeground(self._status_color(item.status))
            status_item.setToolTip(item.reason)
            self.table.setItem(row, 4, status_item)

        self._update_plan_summary()

    def _on_row_action_changed(self, rel_path: str, combo: QComboBox) -> None:
        action: DiffAction = combo.currentData()
        override_item_action(self._items, rel_path, action)
        self._update_plan_summary()

    def _folder_for_item(self, item: DiffItem) -> str | None:
        if item.rel_path == SINGLE_FILE_KEY:
            return None
        if item.is_dir:
            return item.rel_path
        parent = str(PurePosixPath(item.rel_path.replace("\\", "/")).parent)
        return None if parent in ("", ".") else parent

    def _show_folder_batch_menu(self) -> None:
        if self._view_mode != "diff":
            return
        row = self.table.currentRow()
        if row < 0 or row >= len(self._visible_items):
            QMessageBox.information(self, "提示", "请先在表格中选中任意一行目录或目录下的文件。")
            return
        folder = self._folder_for_item(self._visible_items[row])
        if not folder:
            QMessageBox.information(self, "提示", "当前选中项处于根目录，请直接点击上方一键策略按钮。")
            return
        menu = self._build_folder_menu(folder)
        menu.exec(self.btn_folder_batch.mapToGlobal(self.btn_folder_batch.rect().bottomLeft()))

    def _on_context_menu(self, pos) -> None:
        if self._view_mode != "diff":
            return
        index = self.table.indexAt(pos)
        if not index.isValid():
            return
        row = index.row()
        if row < 0 or row >= len(self._visible_items):
            return
        folder = self._folder_for_item(self._visible_items[row])
        if not folder:
            return
        menu = self._build_folder_menu(folder)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _build_folder_menu(self, folder: str) -> QMenu:
        menu = QMenu(self)
        act_bkp_lr = menu.addAction(f"目录「{folder}」仅备份（左→右，不删右侧）")
        act_bkp_rl = menu.addAction(f"目录「{folder}」仅备份（右→左，不删左侧）")
        menu.addSeparator()
        act_left = menu.addAction(f"目录「{folder}」镜像：全部以左边为准（会删右侧多余）")
        act_right = menu.addAction(f"目录「{folder}」镜像：全部以右边为准（会删左侧多余）")
        act_merge = menu.addAction(f"目录「{folder}」双向合并（保留较新，不删除）")
        act_skip = menu.addAction(f"目录「{folder}」全部跳过")
        act_bkp_lr.triggered.connect(lambda: self._apply_folder_override(folder, "backup_left_to_right"))
        act_bkp_rl.triggered.connect(lambda: self._apply_folder_override(folder, "backup_right_to_left"))
        act_left.triggered.connect(lambda: self._apply_folder_override(folder, "mirror_left"))
        act_right.triggered.connect(lambda: self._apply_folder_override(folder, "mirror_right"))
        act_merge.triggered.connect(lambda: self._apply_folder_override(folder, "bidirectional_merge"))
        act_skip.triggered.connect(lambda: self._apply_folder_override(folder, "skip_all"))
        return menu

    def _apply_folder_override(self, folder: str, strategy: StrategyChoice) -> None:
        override_folder_strategy(self._items, folder, strategy)
        self._refresh_table()

    def _update_plan_summary(self) -> None:
        summary = summarize_plan(self._items)
        self.stats_label.setText(
            f"仅左: {summary['left_only']}  |  仅右: {summary['right_only']}  |  "
            f"修改: {summary['modified']}  |  移动: {summary['moved']}  |  "
            f"冲突: {summary['conflict']}  |  已一致: {summary['identical']}"
        )
        total_moves = summary["move_right_to_left_path"] + summary["move_left_to_right_path"]
        total_ops = (
            summary["copy_left_to_right"]
            + summary["copy_right_to_left"]
            + summary["delete_left"]
            + summary["delete_right"]
            + total_moves
        )
        plan_parts = [
            f"左→右 {summary['copy_left_to_right']}",
            f"右→左 {summary['copy_right_to_left']}",
        ]
        if total_moves:
            plan_parts.append(f"原地移动 {total_moves}")
        plan_parts.extend(
            [
                f"删除左 {summary['delete_left']}",
                f"删除右 {summary['delete_right']}",
                f"传输量 {format_bytes(summary['bytes_to_transfer'])}",
            ]
        )
        self.plan_label.setText("计划：" + " | ".join(plan_parts))
        busy = self.is_busy()
        self.btn_execute.setEnabled(not busy and self._view_mode == "diff" and total_ops > 0)

    def _on_execute_clicked(self) -> None:
        summary = summarize_plan(self._items)
        total_deletes = summary["delete_left"] + summary["delete_right"]
        policy_label = DELETE_POLICY_LABELS.get(self.task.delete_policy, self.task.delete_policy)

        confirm_msg = (
            f"即将执行同步任务「{self.task.name}」：\n\n"
            f"• 复制 左 → 右：{summary['copy_left_to_right']} 项\n"
            f"• 复制 右 → 左：{summary['copy_right_to_left']} 项\n"
            f"• 原地移动右侧 → 左侧位置：{summary['move_right_to_left_path']} 项（零重传）\n"
            f"• 原地移动左侧 → 右侧位置：{summary['move_left_to_right_path']} 项（零重传）\n"
            f"• 删除右侧：{summary['delete_right']} 项\n"
            f"• 删除左侧：{summary['delete_left']} 项\n"
            f"• 预计传输数据量：{format_bytes(summary['bytes_to_transfer'])}\n"
            f"• 删除策略：{policy_label}"
        )
        if total_deletes > 0:
            confirm_msg += "\n\n注意：本次操作包含删除，请确认以哪边为准无误。"

        reply = QMessageBox.question(
            self,
            "确认执行同步",
            confirm_msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self._cancel_event.clear()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self._set_busy(True, "正在准备执行…")

        worker = _ExecuteWorker(self.task, self._items, self._cancel_event)
        worker.progress.connect(self._on_exec_progress)
        worker.finished_exec.connect(self._on_exec_finished)
        worker.failed_exec.connect(self._on_exec_failed)
        self._exec_worker = worker
        worker.start()

    def _on_exec_progress(self, progress: SyncProgress) -> None:
        if progress.total_items > 0:
            pct = int(min(100, (progress.current_index / progress.total_items) * 100))
            self.progress_bar.setValue(pct)
        label = progress.phase
        if progress.current_path:
            label += f": {progress.current_path}"
        if progress.bytes_total > 0:
            label += f" ({format_bytes(progress.bytes_done)} / {format_bytes(progress.bytes_total)})"
        self.progress_label.setText(label)

    def _on_exec_finished(self, result: SyncResult) -> None:
        self.progress_bar.setValue(100 if result.success else self.progress_bar.value())
        self.progress_label.setText(result.summary_text())
        self.task_store.record_sync_result(self.task, result, trigger="manual")
        latest = self.task_store.get_task(self.task.id)
        if latest is not None:
            self.task = latest
        self._set_busy(False)
        self._show_execution_results(result)
        self.sync_completed.emit(result)

        lines = [result.summary_text()]
        if result.operations_truncated:
            lines.append("明细列表展示前 2,000 条（完整统计见上方汇总，已自动保存至「同步记录」）。")
        if result.notes:
            lines.append("备注：" + "；".join(result.notes[:3]))
        if result.errors:
            lines.append("错误：" + "；".join(result.errors[:3]))
            level = "warning"
        elif result.cancelled:
            level = "info"
        else:
            level = "success"
        lines.append("上方列表已展示本次同步与删除明细；如需重新核对差异，可点击右上角「重新扫描」。")
        self._show_result_banner("\n".join(lines), level=level)

    def _on_exec_failed(self, error: str) -> None:
        logger.error("同步执行异常 | 任务=%s | 错误=%s", self.task.name, error)
        self.progress_label.setText("执行失败")
        self.task_store.record_sync_failure(self.task, error, trigger="manual")
        latest = self.task_store.get_task(self.task.id)
        if latest is not None:
            self.task = latest
        self._set_busy(False)
        self.sync_completed.emit(None)
        QMessageBox.critical(self, "同步执行异常", error)

    def _cancel_active_operation(self) -> None:
        logger.info("用户请求取消任务操作 | 任务=%s", self.task.name)
        self._cancel_event.set()
        self.progress_label.setText("正在取消…")

    def closeEvent(self, event) -> None:
        busy = self.is_busy()
        if busy:
            self._cancel_event.set()
            if self._scan_worker is not None:
                self._scan_worker.wait(1500)
            if self._exec_worker is not None:
                self._exec_worker.wait(1500)
            if self._fast_worker is not None:
                self._fast_worker.wait(1500)
        self.window_closed.emit()
        super().closeEvent(event)

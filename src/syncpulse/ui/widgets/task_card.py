"""Home page card widget representing a single SyncTask."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)

from syncpulse.core.models import SyncTask
from syncpulse.ui.theme import STRATEGY_LABELS, format_iso_local


class TaskCard(QFrame):
    """Displays task summary, sync endpoints, status badges, and action buttons."""

    sync_clicked = Signal(str)
    preview_clicked = Signal(str)
    history_clicked = Signal(str)
    edit_clicked = Signal(str)
    delete_clicked = Signal(str)
    schedule_toggled = Signal(str)

    def __init__(self, task: SyncTask, parent=None) -> None:
        super().__init__(parent)
        self.task = task
        self.setObjectName("Card")
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)

        # Top row: Task name + badges
        top = QHBoxLayout()
        title = QLabel(self.task.name)
        title.setStyleSheet("font-size: 15px; font-weight: 700; color: #0F172A;")
        top.addWidget(title)
        top.addSpacing(6)

        strat_badge = QLabel(STRATEGY_LABELS.get(self.task.default_strategy, self.task.default_strategy))
        strat_badge.setObjectName(
            "BadgeGreen" if self.task.default_strategy.startswith("backup_") else "BadgeBlue"
        )
        top.addWidget(strat_badge)

        if self.task.schedule_enabled:
            sched_badge = QLabel(f"定时 · 每 {self.task.schedule_interval_minutes} 分钟")
            sched_badge.setObjectName("BadgeGreen")
        else:
            sched_badge = QLabel("仅手动")
            sched_badge.setObjectName("BadgeSlate")
        top.addWidget(sched_badge)

        if self.task.selected_paths:
            sel_badge = QLabel(f"局部勾选 · {len(self.task.selected_paths)} 项")
            sel_badge.setObjectName("BadgeAmber")
            sel_badge.setToolTip("仅同步以下已勾选项：\n" + "\n".join(self.task.selected_paths))
            top.addWidget(sel_badge)

        top.addStretch()

        status_text, status_obj = self._status_badge()
        status_badge = QLabel(status_text)
        status_badge.setObjectName(status_obj)
        top.addWidget(status_badge)
        layout.addLayout(top)

        # Endpoints row
        ep_row = QHBoxLayout()
        left_label = QLabel(self.task.left.display_label())
        left_label.setStyleSheet("color: #334155;")
        left_label.setWordWrap(True)
        left_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        left_label.setToolTip(self.task.left.display_label())
        arrow = QLabel("  ←→  ")
        arrow.setStyleSheet("color: #2563EB; font-weight: 700; font-size: 14px;")
        right_label = QLabel(self.task.right.display_label())
        right_label.setStyleSheet("color: #334155;")
        right_label.setWordWrap(True)
        right_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        right_label.setToolTip(self.task.right.display_label())
        ep_row.addWidget(left_label, 1)
        ep_row.addWidget(arrow)
        ep_row.addWidget(right_label, 1)
        layout.addLayout(ep_row)

        # Bottom row: last sync info + action buttons
        bottom = QHBoxLayout()
        last_time = format_iso_local(self.task.last_sync_at)
        summary = f"上次同步：{last_time}"
        if self.task.last_sync_summary:
            summary += f"  |  {self.task.last_sync_summary}"
        info_label = QLabel(summary)
        info_label.setStyleSheet("font-size: 12px; color: #64748B;")
        info_label.setWordWrap(True)
        info_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        info_label.setToolTip(summary)
        bottom.addWidget(info_label, 1)

        is_mirror = self.task.default_strategy in ("mirror_left", "mirror_right")
        if is_mirror:
            btn_sync = QPushButton("直接镜像同步")
            btn_sync.setToolTip("跳过慢速哈希与预览，按大小与修改时间快速镜像同步")
        else:
            btn_sync = QPushButton("对比与同步")
        btn_sync.setObjectName("PrimaryButton")
        btn_sync.clicked.connect(lambda: self.sync_clicked.emit(self.task.id))

        btn_history = QPushButton("记录")
        btn_history.clicked.connect(lambda: self.history_clicked.emit(self.task.id))

        btn_sched = QPushButton("暂停定时" if self.task.schedule_enabled else "开启定时")
        btn_sched.clicked.connect(lambda: self.schedule_toggled.emit(self.task.id))

        btn_edit = QPushButton("编辑")
        btn_edit.clicked.connect(lambda: self.edit_clicked.emit(self.task.id))

        btn_del = QPushButton("删除")
        btn_del.setObjectName("DangerButton")
        btn_del.clicked.connect(lambda: self.delete_clicked.emit(self.task.id))

        bottom.addWidget(btn_sync)
        if is_mirror:
            btn_preview = QPushButton("对比")
            btn_preview.setToolTip("先完整扫描并对比文件差异，再手动确认执行")
            btn_preview.clicked.connect(lambda: self.preview_clicked.emit(self.task.id))
            bottom.addWidget(btn_preview)
        bottom.addWidget(btn_history)
        bottom.addWidget(btn_sched)
        bottom.addWidget(btn_edit)
        bottom.addWidget(btn_del)
        layout.addLayout(bottom)

    def _status_badge(self) -> tuple[str, str]:
        status = self.task.last_sync_status
        if status == "success":
            return "最近同步成功", "BadgeGreen"
        if status == "partial_error":
            return "部分失败", "BadgeAmber"
        if status == "cancelled":
            return "已取消", "BadgeSlate"
        return "待同步", "BadgeSlate"

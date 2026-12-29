"""Detail dialog displaying a persisted SyncHistoryEntry and its per-file operations."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from syncpulse.core.models import SyncHistoryEntry
from syncpulse.ui.theme import ACTION_LABELS, format_bytes, format_iso_local


class SyncRecordDetailDialog(QDialog):
    """Displays metadata and file-by-file operations for a single persisted sync record."""

    def __init__(self, entry: SyncHistoryEntry, parent=None) -> None:
        super().__init__(parent)
        self.entry = entry
        self.setWindowTitle(f"同步记录详情 — {entry.task_name}")
        self.resize(940, 650)
        self._build_ui()
        self._populate_ops()

    def _status_badge(self) -> tuple[str, str]:
        if self.entry.cancelled:
            return "已取消", "BadgeSlate"
        if self.entry.errors:
            return f"失败 / 部分失败 ({len(self.entry.errors)})", "BadgeRed"
        return "同步成功", "BadgeGreen"

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # Summary card
        card = QFrame()
        card.setObjectName("Card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(16, 12, 16, 12)
        cl.setSpacing(8)

        head = QHBoxLayout()
        title = QLabel(self.entry.task_name)
        title.setStyleSheet("font-size: 16px; font-weight: 700; color: #0F172A;")
        head.addWidget(title)

        trigger_badge = QLabel("定时同步" if self.entry.trigger == "scheduled" else "手动同步")
        trigger_badge.setObjectName("BadgeBlue")
        trigger_badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        head.addWidget(trigger_badge, alignment=Qt.AlignmentFlag.AlignVCenter)

        st_text, st_obj = self._status_badge()
        status_badge = QLabel(st_text)
        status_badge.setObjectName(st_obj)
        status_badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        head.addWidget(status_badge, alignment=Qt.AlignmentFlag.AlignVCenter)
        head.addStretch()
        cl.addLayout(head)

        form = QFormLayout()
        form.setSpacing(4)
        time_range = (
            f"{format_iso_local(self.entry.started_at)}  →  "
            f"{format_iso_local(self.entry.finished_at)}"
        )
        form.addRow("同步时间:", QLabel(time_range))
        if self.entry.left_label or self.entry.right_label:
            pair_lbl = QLabel(
                f"{self.entry.left_label or '—'}   ←→   {self.entry.right_label or '—'}"
            )
            pair_lbl.setWordWrap(True)
            form.addRow("两端路径:", pair_lbl)
        if self.entry.selected_paths:
            scope_lbl = QLabel(
                f"局部勾选（{len(self.entry.selected_paths)} 项）："
                + "、".join(self.entry.selected_paths[:8])
                + ("…" if len(self.entry.selected_paths) > 8 else "")
            )
            scope_lbl.setWordWrap(True)
            form.addRow("勾选范围:", scope_lbl)
        stats_lbl = QLabel(
            f"左→右 {self.entry.copied_left_to_right}  |  "
            f"右→左 {self.entry.copied_right_to_left}  |  "
            f"删除左 {self.entry.deleted_left}  |  "
            f"删除右 {self.entry.deleted_right}  |  "
            f"跳过 {self.entry.skipped}  |  "
            f"传输量 {format_bytes(self.entry.bytes_transferred)}"
        )
        stats_lbl.setStyleSheet("font-weight: 600; color: #334155;")
        form.addRow("统计汇总:", stats_lbl)
        cl.addLayout(form)
        layout.addWidget(card)

        # Filter bar for per-file ops
        filter_row = QHBoxLayout()
        count_text = f"文件级操作明细（共 {len(self.entry.operations)} 条"
        if self.entry.operations_truncated:
            count_text += "，已达记录上限 2000 条"
        count_text += "）"
        filter_row.addWidget(QLabel(f"<b>{count_text}</b>"), 1)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("筛选明细路径或备注…")
        self.search_edit.setMaximumWidth(260)
        self.search_edit.textChanged.connect(self._populate_ops)
        filter_row.addWidget(self.search_edit)
        layout.addLayout(filter_row)

        # Operations table
        self.ops_table = QTableWidget(0, 4)
        self.ops_table.setHorizontalHeaderLabels(["操作", "文件 / 目录路径", "大小", "结果 / 备注"])
        self.ops_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.ops_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.ops_table.setAlternatingRowColors(True)
        self.ops_table.verticalHeader().setVisible(False)
        hdr = self.ops_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.ops_table, 1)

        if not self.entry.operations:
            empty_hint = QLabel("提示：该次同步无实际文件变更（或为旧版记录不含明细）。")
            empty_hint.setObjectName("PageSubtitle")
            layout.addWidget(empty_hint)

        # Errors & notes box (shown only if non-empty)
        if self.entry.errors or self.entry.notes:
            lines: list[str] = []
            for err in self.entry.errors:
                lines.append(f"[错误] {err}")
            for note in self.entry.notes:
                lines.append(f"[备注] {note}")
            box = QPlainTextEdit()
            box.setReadOnly(True)
            box.setFixedHeight(92)
            box.setPlainText("\n".join(lines))
            layout.addWidget(box)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_close = QPushButton("关闭")
        btn_close.setObjectName("PrimaryButton")
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)

    def _populate_ops(self) -> None:
        keyword = self.search_edit.text().strip().lower()
        filtered = [
            op
            for op in self.entry.operations
            if not keyword
            or keyword in op.display_name.lower()
            or keyword in op.detail.lower()
            or keyword in ACTION_LABELS.get(op.action, op.action).lower()
        ]
        self.ops_table.setRowCount(len(filtered))
        for row, op in enumerate(filtered):
            act_item = QTableWidgetItem(ACTION_LABELS.get(op.action, op.action))
            if not op.success:
                act_item.setForeground(QColor("#B91C1C"))
            elif op.action in ("delete_left", "delete_right"):
                act_item.setForeground(QColor("#B45309"))
            else:
                act_item.setForeground(QColor("#1D4ED8"))
            self.ops_table.setItem(row, 0, act_item)

            prefix = "[目录] " if op.is_dir else ""
            path_item = QTableWidgetItem(f"{prefix}{op.display_name}")
            path_item.setToolTip(op.rel_path)
            self.ops_table.setItem(row, 1, path_item)

            size_text = "—" if op.is_dir else format_bytes(op.size)
            size_item = QTableWidgetItem(size_text)
            size_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.ops_table.setItem(row, 2, size_item)

            detail_text = op.detail or ("成功" if op.success else "失败")
            detail_item = QTableWidgetItem(detail_text)
            detail_item.setForeground(QColor("#15803D") if op.success else QColor("#B91C1C"))
            detail_item.setToolTip(detail_text)
            self.ops_table.setItem(row, 3, detail_item)

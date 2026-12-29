"""Interactive dialog asking the user which side's path is the truth for moved files."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from syncpulse.core.models import DiffAction, DiffItem
from syncpulse.ui.theme import ACTION_LABELS, format_bytes

_HINT_LABELS: dict[str, str] = {
    "left_moved": "上次在右侧（疑似左侧已移）",
    "right_moved": "上次在左侧（疑似右侧已移）",
    "unknown": "首次/无法判断，请手动确认",
}


class MoveResolutionDialog(QDialog):
    """Prompts the user to choose the authoritative location for content-identical moved files."""

    def __init__(
        self,
        moved_items: list[DiffItem],
        left_label: str,
        right_label: str,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._moved_items = moved_items
        self._left_label = left_label
        self._right_label = right_label
        self.chosen_actions: dict[str, DiffAction] = {
            item.rel_path: (
                item.action
                if item.action in ("move_right_to_left_path", "move_left_to_right_path", "skip")
                else "skip"
            )
            for item in moved_items
        }
        self._combos: list[tuple[str, QComboBox]] = []

        self.setWindowTitle(f"检测到 {len(moved_items)} 个文件位置变化 — 请确认以哪边为准")
        self.resize(1020, 560)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        banner = QFrame()
        banner.setObjectName("Card")
        bl = QVBoxLayout(banner)
        bl.setContentsMargins(16, 12, 16, 12)
        bl.setSpacing(4)
        title = QLabel(
            f"<b>检测到 {len(self._moved_items)} 个文件内容完全一致（SHA-256 严格 1:1 匹配），"
            "但两侧存放位置不同</b>"
        )
        title.setStyleSheet("font-size: 14px; color: #0F172A;")
        title.setWordWrap(True)
        sub = QLabel(
            "请选择以哪边的位置为准。确认后将直接在对应端<b>原地移动/重命名</b>"
            "（零流量重传、不覆盖已有不同文件）。\n"
            f"左侧：{self._left_label}   ←→   右侧：{self._right_label}"
        )
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        bl.addWidget(title)
        bl.addWidget(sub)
        layout.addWidget(banner)

        # Quick decision bar
        bar = QFrame()
        bar.setObjectName("SubCard")
        bar_l = QHBoxLayout(bar)
        bar_l.setContentsMargins(12, 8, 12, 8)
        bar_l.addWidget(QLabel("<b>一键选择：</b>"))

        btn_left = QPushButton("全部以左侧位置为准（移动右侧）")
        btn_left.setObjectName("PrimaryButton")
        btn_left.clicked.connect(lambda: self._apply_all("move_right_to_left_path"))

        btn_right = QPushButton("全部以右侧位置为准（移动左侧）")
        btn_right.clicked.connect(lambda: self._apply_all("move_left_to_right_path"))

        btn_skip = QPushButton("全部跳过（稍后手动处理）")
        btn_skip.clicked.connect(lambda: self._apply_all("skip"))

        bar_l.addWidget(btn_left)
        bar_l.addWidget(btn_right)
        bar_l.addWidget(btn_skip)
        bar_l.addStretch()
        layout.addWidget(bar)

        # Table of moved pairs
        self.table = QTableWidget(len(self._moved_items), 5)
        self.table.setHorizontalHeaderLabels(
            ["左侧存放位置", "右侧存放位置", "大小 / 校验", "基线提示", "移动方向（可逐项改选）"]
        )
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(4, 168)

        self._combos.clear()
        for row, item in enumerate(self._moved_items):
            l_item = QTableWidgetItem(item.left_rel_path)
            l_item.setToolTip(item.left_rel_path)
            r_item = QTableWidgetItem(item.right_rel_path)
            r_item.setToolTip(item.right_rel_path)
            size = item.left_entry.size if item.left_entry else (
                item.right_entry.size if item.right_entry else 0
            )
            short_hash = item.sha256[:8] if item.sha256 else "—"
            info_item = QTableWidgetItem(f"{format_bytes(size)} · #{short_hash}")
            info_item.setToolTip(f"SHA-256: {item.sha256}")
            info_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

            hint_text = _HINT_LABELS.get(item.moved_hint, _HINT_LABELS["unknown"])
            hint_item = QTableWidgetItem(hint_text)
            hint_item.setToolTip(item.reason)

            combo = QComboBox()
            for key in ("move_right_to_left_path", "move_left_to_right_path", "skip"):
                combo.addItem(ACTION_LABELS[key], key)
            idx = combo.findData(self.chosen_actions[item.rel_path])
            if idx >= 0:
                combo.setCurrentIndex(idx)
            rp = item.rel_path
            combo.currentIndexChanged.connect(
                lambda _i, key=rp, cb=combo: self._on_combo_changed(key, cb)
            )
            self._combos.append((rp, combo))

            self.table.setItem(row, 0, l_item)
            self.table.setItem(row, 1, r_item)
            self.table.setItem(row, 2, info_item)
            self.table.setItem(row, 3, hint_item)
            self.table.setCellWidget(row, 4, combo)

        layout.addWidget(self.table, 1)

        footer = QHBoxLayout()
        note = QLabel("安全说明：未确认的移动项默认跳过，不会误删或误覆盖任何数据。")
        note.setObjectName("PageSubtitle")
        footer.addWidget(note, 1)

        btn_cancel = QPushButton("稍后在差异表处理")
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton("确认以上移动方向")
        btn_ok.setObjectName("SuccessButton")
        btn_ok.clicked.connect(self.accept)
        footer.addWidget(btn_cancel)
        footer.addWidget(btn_ok)
        layout.addLayout(footer)

    def _on_combo_changed(self, rel_path: str, combo: QComboBox) -> None:
        self.chosen_actions[rel_path] = combo.currentData()

    def _apply_all(self, action: DiffAction) -> None:
        for rel_path, combo in self._combos:
            idx = combo.findData(action)
            if idx >= 0:
                combo.setCurrentIndex(idx)
            self.chosen_actions[rel_path] = action

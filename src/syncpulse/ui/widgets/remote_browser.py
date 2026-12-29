"""Remote LAN peer filesystem browser dialog."""

from __future__ import annotations

from pathlib import PureWindowsPath
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from syncpulse.core.endpoints import LanPeerEndpoint
from syncpulse.core.models import EndpointConfig, TargetKind
from syncpulse.ui.theme import format_bytes, format_timestamp


class RemoteBrowserDialog(QDialog):
    """Browse a remote LAN peer's drives, directories, and files."""

    def __init__(
        self,
        peer_host: str,
        peer_port: int,
        peer_token: str,
        parent=None,
        initial_path: str = "",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"浏览远程设备 ({peer_host}:{peer_port})")
        self.resize(720, 480)

        self._endpoint = LanPeerEndpoint(
            EndpointConfig(
                endpoint_type="lan",
                target_kind="directory",
                peer_host=peer_host,
                peer_port=peer_port,
                peer_token=peer_token,
            )
        )
        self._current_path: str = ""
        self._showing_drives = True
        self._entries: list[dict[str, Any]] = []
        self.selected_path: str = ""
        self.selected_kind: TargetKind = "directory"

        self._build_ui()
        if initial_path:
            self._load_directory(initial_path)
        else:
            self._load_drives()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        nav_row = QHBoxLayout()
        self.btn_drives = QPushButton("磁盘列表")
        self.btn_drives.clicked.connect(self._load_drives)
        self.btn_up = QPushButton("上一级")
        self.btn_up.clicked.connect(self._go_up)
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("输入远程路径后回车，例如 D:\\资料")
        self.path_edit.returnPressed.connect(self._on_enter_path)
        self.btn_go = QPushButton("前往")
        self.btn_go.clicked.connect(self._on_enter_path)

        nav_row.addWidget(self.btn_drives)
        nav_row.addWidget(self.btn_up)
        nav_row.addWidget(self.path_edit, 1)
        nav_row.addWidget(self.btn_go)
        layout.addLayout(nav_row)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["名称", "类型", "大小 / 修改时间"])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.cellDoubleClicked.connect(self._on_double_click)
        layout.addWidget(self.table, 1)

        self.status_label = QLabel("提示：双击磁盘或文件夹进入；选中条目或直接使用当前目录。")
        self.status_label.setObjectName("PageSubtitle")
        layout.addWidget(self.status_label)

        btn_row = QHBoxLayout()
        self.btn_select_current = QPushButton("选择当前磁盘/目录")
        self.btn_select_current.clicked.connect(self._select_current_dir)
        self.btn_select_item = QPushButton("选择选中项")
        self.btn_select_item.setObjectName("PrimaryButton")
        self.btn_select_item.clicked.connect(self._select_highlighted_item)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)

        btn_row.addStretch()
        btn_row.addWidget(self.btn_select_current)
        btn_row.addWidget(self.btn_select_item)
        btn_row.addWidget(btn_cancel)
        layout.addLayout(btn_row)

    def _on_enter_path(self) -> None:
        text = self.path_edit.text().strip()
        if not text:
            self._load_drives()
        else:
            self._load_directory(text)

    def _load_drives(self) -> None:
        try:
            drives = self._endpoint.list_drives()
        except Exception as exc:
            QMessageBox.critical(self, "读取失败", f"无法获取远程磁盘列表：{exc}")
            return

        self._showing_drives = True
        self._current_path = ""
        self.path_edit.setText("")
        self.btn_up.setEnabled(False)
        self.btn_select_current.setEnabled(False)
        self._entries = []
        self.table.setRowCount(len(drives))
        for row, drv in enumerate(drives):
            entry = {
                "name": drv.get("name", drv.get("path", "")),
                "full_path": drv.get("path", ""),
                "is_dir": True,
                "is_drive": True,
            }
            self._entries.append(entry)
            self.table.setItem(row, 0, QTableWidgetItem(f"{entry['name']}  ({entry['full_path']})"))
            self.table.setItem(row, 1, QTableWidgetItem("磁盘"))
            free_s = format_bytes(drv.get("free_bytes", 0))
            total_s = format_bytes(drv.get("total_bytes", 0))
            self.table.setItem(row, 2, QTableWidgetItem(f"可用 {free_s} / 共 {total_s}"))

    def _load_directory(self, path: str) -> None:
        try:
            items = self._endpoint.list_children(path)
        except Exception as exc:
            QMessageBox.critical(self, "读取失败", f"无法浏览远程路径 {path}：{exc}")
            return

        self._showing_drives = False
        self._current_path = path
        self.path_edit.setText(path)
        self.btn_up.setEnabled(True)
        self.btn_select_current.setEnabled(True)
        self._entries = []
        self.table.setRowCount(len(items))
        for row, item in enumerate(items):
            is_dir = bool(item.get("is_dir"))
            entry = {
                "name": item.get("name", ""),
                "full_path": item.get("full_path", ""),
                "is_dir": is_dir,
                "is_drive": False,
            }
            self._entries.append(entry)
            self.table.setItem(row, 0, QTableWidgetItem(entry["name"]))
            self.table.setItem(row, 1, QTableWidgetItem("目录" if is_dir else "文件"))
            if is_dir:
                detail = format_timestamp(item.get("mtime"))
            else:
                detail = f"{format_bytes(item.get('size', 0))} · {format_timestamp(item.get('mtime'))}"
            detail_item = QTableWidgetItem(detail)
            detail_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(row, 2, detail_item)

    def _go_up(self) -> None:
        if self._showing_drives or not self._current_path:
            return
        win_path = PureWindowsPath(self._current_path)
        parent = str(win_path.parent)
        if not parent or parent == self._current_path:
            self._load_drives()
        else:
            self._load_directory(parent)

    def _on_double_click(self, row: int, _col: int) -> None:
        if row < 0 or row >= len(self._entries):
            return
        entry = self._entries[row]
        if entry["is_dir"]:
            self._load_directory(entry["full_path"])
        else:
            self.selected_path = entry["full_path"]
            self.selected_kind = "file"
            self.accept()

    def _select_current_dir(self) -> None:
        if not self._current_path:
            return
        self.selected_path = self._current_path
        win_path = PureWindowsPath(self._current_path)
        if len(win_path.parts) == 1 and win_path.drive:
            self.selected_kind = "drive"
        else:
            self.selected_kind = "directory"
        self.accept()

    def _select_highlighted_item(self) -> None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._entries):
            if self._current_path:
                self._select_current_dir()
            else:
                QMessageBox.information(self, "提示", "请先选择一个磁盘、目录或文件。")
            return
        entry = self._entries[row]
        self.selected_path = entry["full_path"]
        if entry.get("is_drive"):
            self.selected_kind = "drive"
        elif entry["is_dir"]:
            self.selected_kind = "directory"
        else:
            self.selected_kind = "file"
        self.accept()

    def closeEvent(self, event) -> None:
        self._endpoint.close()
        super().closeEvent(event)

    def done(self, result: int) -> None:
        self._endpoint.close()
        super().done(result)

"""Endpoint picker widget supporting local drives/dirs/files, SMB shares, and LAN peers."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from syncpulse.core.endpoints import LanPeerEndpoint, list_local_drives
from syncpulse.core.models import EndpointConfig, PeerInfo, TargetKind, normalize_windows_path
from syncpulse.lan.discovery import LanDiscovery
from syncpulse.ui.theme import format_bytes
from syncpulse.ui.widgets.remote_browser import RemoteBrowserDialog


class EndpointPickerWidget(QGroupBox):
    """Configures one side of a sync task (Local/SMB or LAN direct peer)."""

    path_changed = Signal()

    def __init__(
        self,
        title: str,
        discovery: LanDiscovery | None = None,
        parent=None,
    ) -> None:
        super().__init__(title, parent)
        self._discovery = discovery
        self._peers: list[PeerInfo] = []
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(8)

        # Endpoint mode & target kind row
        top_row = QHBoxLayout()
        top_row.addWidget(QLabel("连接方式:"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("本机磁盘 / 目录 / 文件 / SMB共享", "local")
        self.mode_combo.addItem("局域网设备直连（对端开本软件）", "lan")
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        top_row.addWidget(self.mode_combo, 1)

        top_row.addWidget(QLabel("类型:"))
        self.kind_combo = QComboBox()
        self.kind_combo.addItem("磁盘", "drive")
        self.kind_combo.addItem("目录", "directory")
        self.kind_combo.addItem("文件", "file")
        self.kind_combo.setCurrentIndex(1)
        top_row.addWidget(self.kind_combo)
        root.addLayout(top_row)

        self.mode_stack = QStackedWidget()

        # Page 0: Local / SMB
        local_page = QWidget()
        local_layout = QVBoxLayout(local_page)
        local_layout.setContentsMargins(0, 4, 0, 0)
        local_layout.setSpacing(6)

        self.local_path_edit = QLineEdit()
        self.local_path_edit.setPlaceholderText(r"例如 D:\资料、D:\、D:\报告.docx 或 \\192.168.1.10\Share")
        local_layout.addWidget(self.local_path_edit)

        local_btns = QHBoxLayout()
        btn_drive = QPushButton("选择磁盘")
        btn_drive.clicked.connect(self._pick_local_drive)
        btn_dir = QPushButton("选择目录")
        btn_dir.clicked.connect(self._pick_local_dir)
        btn_file = QPushButton("选择文件")
        btn_file.clicked.connect(self._pick_local_file)
        local_btns.addWidget(btn_drive)
        local_btns.addWidget(btn_dir)
        local_btns.addWidget(btn_file)
        local_btns.addStretch()
        local_layout.addLayout(local_btns)
        self.mode_stack.addWidget(local_page)

        # Page 1: LAN Peer
        lan_page = QWidget()
        lan_layout = QVBoxLayout(lan_page)
        lan_layout.setContentsMargins(0, 4, 0, 0)
        lan_layout.setSpacing(6)

        peer_row = QHBoxLayout()
        self.peer_combo = QComboBox()
        self.peer_combo.addItem("— 选择已发现的局域网设备，或手动填写下方 IP —", None)
        self.peer_combo.currentIndexChanged.connect(self._on_peer_selected)
        btn_refresh_peers = QPushButton("刷新设备")
        btn_refresh_peers.clicked.connect(self.refresh_peers)
        peer_row.addWidget(self.peer_combo, 1)
        peer_row.addWidget(btn_refresh_peers)
        lan_layout.addLayout(peer_row)

        form = QFormLayout()
        form.setSpacing(6)
        conn_row = QHBoxLayout()
        self.host_edit = QLineEdit()
        self.host_edit.setPlaceholderText("例如 192.168.1.25")
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(18765)
        conn_row.addWidget(self.host_edit, 1)
        conn_row.addWidget(QLabel("端口:"))
        conn_row.addWidget(self.port_spin)
        form.addRow("对端 IP:", conn_row)

        token_row = QHBoxLayout()
        self.token_edit = QLineEdit()
        self.token_edit.setPlaceholderText("对端软件显示的 6 位配对码（PIN）")
        btn_test = QPushButton("测试连接")
        btn_test.clicked.connect(self._test_lan_connection)
        token_row.addWidget(self.token_edit, 1)
        token_row.addWidget(btn_test)
        form.addRow("配对码:", token_row)

        remote_path_row = QHBoxLayout()
        self.lan_path_edit = QLineEdit()
        self.lan_path_edit.setPlaceholderText(r"远程路径，例如 D:\备份")
        btn_browse = QPushButton("浏览远程")
        btn_browse.setObjectName("PrimaryButton")
        btn_browse.clicked.connect(self._browse_remote)
        remote_path_row.addWidget(self.lan_path_edit, 1)
        remote_path_row.addWidget(btn_browse)
        form.addRow("远程路径:", remote_path_row)

        lan_layout.addLayout(form)
        self.mode_stack.addWidget(lan_page)

        root.addWidget(self.mode_stack)
        self.mode_combo.currentIndexChanged.connect(lambda _i: self.path_changed.emit())
        self.kind_combo.currentIndexChanged.connect(lambda _i: self.path_changed.emit())
        self.local_path_edit.textChanged.connect(lambda _t: self.path_changed.emit())
        self.lan_path_edit.textChanged.connect(lambda _t: self.path_changed.emit())
        self.host_edit.textChanged.connect(lambda _t: self.path_changed.emit())
        self.refresh_peers()

    def _on_mode_changed(self, _index: int) -> None:
        is_lan = self.mode_combo.currentData() == "lan"
        self.mode_stack.setCurrentIndex(1 if is_lan else 0)

    def refresh_peers(self) -> None:
        self.peer_combo.blockSignals(True)
        self.peer_combo.clear()
        self.peer_combo.addItem("— 选择已发现的局域网设备，或手动填写下方 IP —", None)
        self._peers = self._discovery.get_peers() if self._discovery is not None else []
        for peer in self._peers:
            self.peer_combo.addItem(f"{peer.device_name} ({peer.host}:{peer.port})", peer)
        self.peer_combo.blockSignals(False)

    def _on_peer_selected(self, index: int) -> None:
        peer = self.peer_combo.itemData(index)
        if peer is None:
            return
        self.host_edit.setText(peer.host)
        self.port_spin.setValue(peer.port)

    def _set_kind(self, kind: TargetKind) -> None:
        idx = self.kind_combo.findData(kind)
        if idx >= 0:
            self.kind_combo.setCurrentIndex(idx)

    def set_path_and_kind(self, path: str, target_kind: TargetKind) -> None:
        """Update only the endpoint path and kind while preserving LAN connection details."""
        norm = normalize_windows_path(path)
        if self.mode_combo.currentData() == "lan":
            self.lan_path_edit.setText(norm)
        else:
            self.local_path_edit.setText(norm)
        self._set_kind(target_kind)

    def _pick_local_drive(self) -> None:
        drives = list_local_drives()
        if not drives:
            QMessageBox.information(self, "提示", "未检测到可用磁盘。")
            return
        menu = QMenu(self)
        for drv in drives:
            label = (
                f"{drv['name']}  {drv['path']}  "
                f"(可用 {format_bytes(drv['free_bytes'])} / 共 {format_bytes(drv['total_bytes'])})"
            )
            action = menu.addAction(label)
            action.setData(drv["path"])
        chosen = menu.exec(self.sender().mapToGlobal(self.sender().rect().bottomLeft()))
        if chosen is not None:
            self.local_path_edit.setText(str(chosen.data()))
            self._set_kind("drive")

    def _pick_local_dir(self) -> None:
        start = self.local_path_edit.text().strip()
        path = QFileDialog.getExistingDirectory(self, "选择目录", start)
        if path:
            self.local_path_edit.setText(normalize_windows_path(path))
            self._set_kind("directory")

    def _pick_local_file(self) -> None:
        start = self.local_path_edit.text().strip()
        path, _ = QFileDialog.getOpenFileName(self, "选择文件", start)
        if path:
            self.local_path_edit.setText(normalize_windows_path(path))
            self._set_kind("file")

    def _test_lan_connection(self) -> None:
        host = self.host_edit.text().strip()
        token = self.token_edit.text().strip()
        if not host:
            QMessageBox.warning(self, "提示", "请先填写对端 IP 地址。")
            return
        if not token:
            QMessageBox.warning(self, "提示", "请先填写对端显示的配对码（PIN）。")
            return
        ep = LanPeerEndpoint(
            EndpointConfig(
                endpoint_type="lan",
                peer_host=host,
                peer_port=self.port_spin.value(),
                peer_token=token,
            ),
            timeout=10.0,
        )
        try:
            ok, message = ep.test_connection()
        finally:
            ep.close()
        if ok:
            QMessageBox.information(self, "连接成功", message)
        else:
            QMessageBox.warning(self, "连接失败", message)

    def _browse_remote(self) -> None:
        host = self.host_edit.text().strip()
        token = self.token_edit.text().strip()
        if not host or not token:
            QMessageBox.warning(self, "提示", "请先填写对端 IP 和配对码（PIN）。")
            return
        dlg = RemoteBrowserDialog(
            peer_host=host,
            peer_port=self.port_spin.value(),
            peer_token=token,
            parent=self,
            initial_path=self.lan_path_edit.text().strip(),
        )
        if dlg.exec() == RemoteBrowserDialog.DialogCode.Accepted and dlg.selected_path:
            self.lan_path_edit.setText(normalize_windows_path(dlg.selected_path))
            self._set_kind(dlg.selected_kind)

    def get_config(self) -> EndpointConfig:
        endpoint_type = self.mode_combo.currentData()
        target_kind: TargetKind = self.kind_combo.currentData()
        if endpoint_type == "lan":
            peer = self.peer_combo.currentData()
            peer_name = peer.device_name if peer is not None else self.host_edit.text().strip()
            return EndpointConfig(
                endpoint_type="lan",
                target_kind=target_kind,
                path=self.lan_path_edit.text().strip(),
                peer_host=self.host_edit.text().strip(),
                peer_port=self.port_spin.value(),
                peer_token=self.token_edit.text().strip(),
                peer_name=peer_name,
            )
        return EndpointConfig(
            endpoint_type="local",
            target_kind=target_kind,
            path=self.local_path_edit.text().strip(),
        )

    def set_config(self, config: EndpointConfig) -> None:
        idx = self.mode_combo.findData(config.endpoint_type)
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)
        self._set_kind(config.target_kind)
        if config.endpoint_type == "lan":
            self.host_edit.setText(config.peer_host)
            self.port_spin.setValue(config.peer_port)
            self.token_edit.setText(config.peer_token)
            self.lan_path_edit.setText(config.path)
        else:
            self.local_path_edit.setText(config.path)
        self._on_mode_changed(0)

    def validate(self) -> str | None:
        cfg = self.get_config()
        if cfg.endpoint_type == "lan":
            if not cfg.peer_host:
                return "请填写对端 IP 地址"
            if not cfg.peer_token:
                return "请填写对端配对码（PIN）"
        if not cfg.path:
            return "请选择或填写路径（磁盘、目录或文件）"
        return None

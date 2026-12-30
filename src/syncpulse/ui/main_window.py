"""Main application window with sidebar navigation and service lifecycle."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QGuiApplication,
    QSyntaxHighlighter,
    QTextCharFormat,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from syncpulse import APP_NAME, __version__
from syncpulse.core.diff_engine import compare_endpoints, should_scan_destination_full
from syncpulse.core.endpoints import create_endpoint
from syncpulse.core.executor import execute_diff_items
from syncpulse.core.models import AppSettings, SyncHistoryEntry, SyncTask, generate_pin
from syncpulse.core.scheduler import TaskScheduler
from syncpulse.lan.discovery import LanDiscovery
from syncpulse.lan.server import LanServer, get_local_ips
from syncpulse.storage.config_store import ConfigStore
from syncpulse.storage.runtime_log import (
    clear_runtime_log,
    export_runtime_log,
    read_runtime_log_entries,
    setup_runtime_logging,
)
from syncpulse.storage.task_store import TaskStore
from syncpulse.ui.dialogs.diff_sync_dialog import DiffSyncDialog
from syncpulse.ui.dialogs.task_editor import TaskEditorDialog
from syncpulse.ui.theme import (
    DELETE_POLICY_LABELS,
    format_bytes,
    format_iso_local,
)
from syncpulse.ui.widgets.sync_record_dialog import SyncRecordDetailDialog
from syncpulse.ui.widgets.task_card import TaskCard

logger = logging.getLogger(__name__)


class _LogSyntaxHighlighter(QSyntaxHighlighter):
    """Highlight runtime log levels and traceback lines for rapid anomaly triage."""

    def __init__(self, document) -> None:
        super().__init__(document)
        self._err_fmt = QTextCharFormat()
        self._err_fmt.setForeground(QColor("#DC2626"))
        self._err_fmt.setFontWeight(QFont.Weight.Bold)

        self._trace_fmt = QTextCharFormat()
        self._trace_fmt.setForeground(QColor("#B91C1C"))

        self._warn_fmt = QTextCharFormat()
        self._warn_fmt.setForeground(QColor("#B45309"))
        self._warn_fmt.setFontWeight(QFont.Weight.DemiBold)

        self._info_fmt = QTextCharFormat()
        self._info_fmt.setForeground(QColor("#2563EB"))

    def highlightBlock(self, text: str) -> None:
        if "[ERROR]" in text or "[CRITICAL]" in text:
            self.setFormat(0, len(text), self._err_fmt)
        elif "[WARNING]" in text:
            self.setFormat(0, len(text), self._warn_fmt)
        elif (
            text.startswith(("Traceback ", "  File ", "    "))
            or text.endswith("Error")
            or "Exception:" in text
        ):
            self.setFormat(0, len(text), self._trace_fmt)
        elif "[INFO]" in text:
            idx = text.find("[INFO]")
            self.setFormat(idx, 6, self._info_fmt)


class MainWindow(QMainWindow):
    """SyncPulse main window hosting tasks, LAN devices, history logs, and settings."""

    scheduled_task_ready = Signal(object)

    def __init__(
        self,
        config_store: ConfigStore | None = None,
        task_store: TaskStore | None = None,
        start_services: bool = True,
    ) -> None:
        super().__init__()
        self.config_store = config_store or ConfigStore()
        self.task_store = task_store or TaskStore()
        self.runtime_log_path = setup_runtime_logging(self.task_store.history_path.parent)
        self.settings: AppSettings = self.config_store.load()
        self._start_services_enabled = start_services

        self.lan_server = LanServer(
            get_token_fn=lambda: self.settings.lan_token,
            get_device_info_fn=lambda: (self.settings.device_id, self.settings.device_name),
            bind_host="0.0.0.0",
            port=self.settings.lan_port,
        )
        self.discovery = LanDiscovery(
            device_id=self.settings.device_id,
            device_name=self.settings.device_name,
            service_port=self.settings.lan_port,
            discovery_port=self.settings.discovery_port,
        )
        self.scheduler = TaskScheduler(
            list_tasks_fn=self.task_store.list_tasks,
            on_trigger=lambda task: self.scheduled_task_ready.emit(task),
        )
        self.scheduled_task_ready.connect(self._run_scheduled_task)

        self.setWindowTitle(f"{APP_NAME} v{__version__} — 文件数据同步")
        self.resize(1180, 760)
        self.setMinimumSize(940, 620)

        self._filtered_history: list[SyncHistoryEntry] = []
        self._nav_buttons: list[QPushButton] = []
        self._open_sync_dialogs: dict[str, DiffSyncDialog] = {}
        self._log_refresh_timer = QTimer(self)
        self._log_refresh_timer.setInterval(2000)
        self._log_refresh_timer.timeout.connect(self.refresh_runtime_log)
        self._build_ui()
        self.refresh_tasks()
        self.refresh_history()
        self._load_settings_into_form()

        if start_services:
            self._apply_lan_service_state()
            self.scheduler.start()
        self._update_lan_status_ui()

        self._peer_timer = QTimer(self)
        self._peer_timer.setInterval(4000)
        self._peer_timer.timeout.connect(self.refresh_peers_table)
        if start_services:
            self._peer_timer.start()

        logger.info(
            "主窗口初始化完成 | 数据目录=%s | 任务数=%d | 服务自动启动=%s",
            self.task_store.history_path.parent,
            len(self.task_store.list_tasks()),
            start_services,
        )

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Sidebar
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(210)
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(16, 22, 16, 18)
        sb_layout.setSpacing(8)

        brand = QLabel(APP_NAME)
        brand.setObjectName("BrandTitle")
        subtitle = QLabel(f"开源桌面同步 · v{__version__}")
        subtitle.setObjectName("BrandSubtitle")
        sb_layout.addWidget(brand)
        sb_layout.addWidget(subtitle)
        sb_layout.addSpacing(20)

        nav_items = [
            ("同步任务", 0),
            ("局域网设备", 1),
            ("同步记录", 2),
            ("运行日志", 3),
            ("设置", 4),
        ]
        for label, idx in nav_items:
            btn = QPushButton(label)
            btn.setObjectName("NavButton")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, i=idx: self.switch_page(i))
            sb_layout.addWidget(btn)
            self._nav_buttons.append(btn)

        sb_layout.addStretch()
        self.sb_lan_label = QLabel("局域网：未启动")
        self.sb_lan_label.setStyleSheet("color: #94A3B8; font-size: 11px;")
        self.sb_lan_label.setWordWrap(True)
        sb_layout.addWidget(self.sb_lan_label)
        root.addWidget(sidebar)

        # Pages stack
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_tasks_page())
        self.stack.addWidget(self._build_lan_page())
        self.stack.addWidget(self._build_logs_page())
        self.stack.addWidget(self._build_runtime_log_page())
        self.stack.addWidget(self._build_settings_page())
        root.addWidget(self.stack, 1)

        self.switch_page(0)

    def _build_tasks_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(14)

        top = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel("同步任务")
        title.setObjectName("PageTitle")
        desc = QLabel("支持本机跨盘、Windows SMB 共享与局域网直连，任意选择磁盘 / 目录 / 文件。")
        desc.setObjectName("PageSubtitle")
        title_box.addWidget(title)
        title_box.addWidget(desc)
        top.addLayout(title_box, 1)

        from PySide6.QtWidgets import QSizePolicy

        self.home_lan_badge = QLabel("局域网待机")
        self.home_lan_badge.setObjectName("BadgeSlate")
        self.home_lan_badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        top.addWidget(self.home_lan_badge, alignment=Qt.AlignmentFlag.AlignVCenter)

        btn_new = QPushButton("+ 新建同步任务")
        btn_new.setObjectName("PrimaryButton")
        btn_new.clicked.connect(self.open_new_task_dialog)
        top.addWidget(btn_new)
        layout.addLayout(top)

        self.tasks_scroll = QScrollArea()
        self.tasks_scroll.setWidgetResizable(True)
        self.tasks_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tasks_container = QWidget()
        self.tasks_container.setObjectName("TasksContainer")
        self.tasks_list_layout = QVBoxLayout(self.tasks_container)
        self.tasks_list_layout.setContentsMargins(0, 0, 4, 0)
        self.tasks_list_layout.setSpacing(12)
        self.tasks_list_layout.addStretch()
        self.tasks_scroll.setWidget(self.tasks_container)
        layout.addWidget(self.tasks_scroll, 1)
        return page

    def _build_lan_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(14)

        title = QLabel("局域网设备")
        title.setObjectName("PageTitle")
        desc = QLabel("在两台局域网电脑上同时打开 SyncPulse，使用下方 IP 与 6 位配对码即可直连同步。")
        desc.setObjectName("PageSubtitle")
        layout.addWidget(title)
        layout.addWidget(desc)

        local_card = QFrame()
        local_card.setObjectName("Card")
        lc_layout = QVBoxLayout(local_card)
        lc_layout.setContentsMargins(18, 16, 18, 16)
        lc_layout.setSpacing(10)

        head_row = QHBoxLayout()
        head_row.addWidget(QLabel("<b>本机局域网同步服务</b>"))
        self.lan_service_badge = QLabel("未启动")
        self.lan_service_badge.setObjectName("BadgeSlate")
        head_row.addWidget(self.lan_service_badge)
        head_row.addStretch()
        self.btn_toggle_lan = QPushButton("启动服务")
        self.btn_toggle_lan.clicked.connect(self._toggle_lan_service)
        head_row.addWidget(self.btn_toggle_lan)
        lc_layout.addLayout(head_row)

        info_form = QFormLayout()
        self.lbl_local_ips = QLabel(", ".join(get_local_ips()))
        self.lbl_local_port = QLabel(str(self.settings.lan_port))
        pin_row = QHBoxLayout()
        self.lbl_local_pin = QLabel(self.settings.lan_token)
        self.lbl_local_pin.setStyleSheet(
            "font-size: 18px; font-weight: 700; color: #2563EB; letter-spacing: 3px;"
        )
        btn_copy_pin = QPushButton("复制配对码")
        btn_copy_pin.clicked.connect(self._copy_pin)
        btn_regen_pin = QPushButton("重新生成")
        btn_regen_pin.clicked.connect(self._regenerate_pin)
        pin_row.addWidget(self.lbl_local_pin)
        pin_row.addSpacing(10)
        pin_row.addWidget(btn_copy_pin)
        pin_row.addWidget(btn_regen_pin)
        pin_row.addStretch()

        info_form.addRow("本机 IP:", self.lbl_local_ips)
        info_form.addRow("服务端口:", self.lbl_local_port)
        info_form.addRow("配对码 (PIN):", pin_row)
        lc_layout.addLayout(info_form)
        layout.addWidget(local_card)

        peers_header = QHBoxLayout()
        peers_header.addWidget(QLabel("<b>已发现的局域网设备</b>（UDP 自动发现不会广播配对码）"))
        peers_header.addStretch()
        btn_refresh = QPushButton("刷新列表")
        btn_refresh.clicked.connect(self._manual_refresh_peers)
        peers_header.addWidget(btn_refresh)
        layout.addLayout(peers_header)

        self.peers_table = QTableWidget(0, 4)
        self.peers_table.setHorizontalHeaderLabels(["设备名称", "IP 地址", "端口", "协议版本"])
        self.peers_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.peers_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.peers_table.verticalHeader().setVisible(False)
        hdr = self.peers_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.peers_table, 1)
        return page

    def _build_logs_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)

        top = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel("同步记录")
        title.setObjectName("PageTitle")
        desc = QLabel(
            f"持久化保存最近 500 次同步结果与文件级明细（重启软件自动保留） · "
            f"位置：{self.task_store.history_path}"
        )
        desc.setObjectName("PageSubtitle")
        desc.setWordWrap(True)
        title_box.addWidget(title)
        title_box.addWidget(desc)
        top.addLayout(title_box, 1)

        btn_detail = QPushButton("查看详情")
        btn_detail.setObjectName("PrimaryButton")
        btn_detail.clicked.connect(self._open_selected_history_detail)
        btn_export = QPushButton("导出 CSV")
        btn_export.clicked.connect(self._export_history_csv)
        btn_open_dir = QPushButton("打开记录目录")
        btn_open_dir.clicked.connect(self._open_data_dir)
        btn_refresh = QPushButton("刷新")
        btn_refresh.clicked.connect(self.refresh_history)

        top.addWidget(btn_detail)
        top.addWidget(btn_export)
        top.addWidget(btn_open_dir)
        top.addWidget(btn_refresh)
        layout.addLayout(top)

        filter_row = QHBoxLayout()
        self.history_task_filter = QComboBox()
        self.history_task_filter.setMinimumWidth(180)
        self.history_task_filter.addItem("全部任务", "")
        self.history_task_filter.currentIndexChanged.connect(self._apply_history_filter)

        self.history_status_filter = QComboBox()
        self.history_status_filter.addItem("全部状态", "all")
        self.history_status_filter.addItem("成功", "success")
        self.history_status_filter.addItem("失败 / 部分失败", "error")
        self.history_status_filter.addItem("已取消", "cancelled")
        self.history_status_filter.currentIndexChanged.connect(self._apply_history_filter)

        self.history_search_edit = QLineEdit()
        self.history_search_edit.setPlaceholderText("搜索任务名、路径、文件名或错误信息…")
        self.history_search_edit.textChanged.connect(self._apply_history_filter)

        self.history_count_label = QLabel("共 0 条记录")
        self.history_count_label.setObjectName("PageSubtitle")

        filter_row.addWidget(QLabel("任务:"))
        filter_row.addWidget(self.history_task_filter)
        filter_row.addWidget(QLabel("状态:"))
        filter_row.addWidget(self.history_status_filter)
        filter_row.addWidget(self.history_search_edit, 1)
        filter_row.addWidget(self.history_count_label)
        layout.addLayout(filter_row)

        self.logs_table = QTableWidget(0, 6)
        self.logs_table.setHorizontalHeaderLabels(
            ["完成时间", "任务名称", "来源 ←→ 目标", "结果摘要", "传输量", "触发 / 明细"]
        )
        self.logs_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.logs_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.logs_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.logs_table.setAlternatingRowColors(True)
        self.logs_table.verticalHeader().setVisible(False)
        self.logs_table.cellDoubleClicked.connect(
            lambda row, _col: self._open_history_detail_row(row)
        )
        hdr = self.logs_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.logs_table, 1)
        return page

    def _build_runtime_log_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)

        top = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel("运行日志")
        title.setObjectName("PageTitle")
        desc = QLabel(
            "自动记录程序启动、扫描/同步过程、警告与异常堆栈"
            f"（5 MB × 5 份滚动保留，绝不记录配对码） · 位置：{self.runtime_log_path}"
        )
        desc.setObjectName("PageSubtitle")
        desc.setWordWrap(True)
        title_box.addWidget(title)
        title_box.addWidget(desc)
        top.addLayout(title_box, 1)

        btn_refresh = QPushButton("刷新")
        btn_refresh.setObjectName("PrimaryButton")
        btn_refresh.clicked.connect(self.refresh_runtime_log)
        btn_open_dir = QPushButton("打开日志目录")
        btn_open_dir.clicked.connect(self._open_runtime_log_dir)
        btn_export = QPushButton("导出日志")
        btn_export.clicked.connect(self._export_runtime_log)
        btn_clear = QPushButton("清空日志")
        btn_clear.setObjectName("DangerButton")
        btn_clear.clicked.connect(self._clear_runtime_log)

        top.addWidget(btn_refresh)
        top.addWidget(btn_open_dir)
        top.addWidget(btn_export)
        top.addWidget(btn_clear)
        layout.addLayout(top)

        filter_row = QHBoxLayout()
        self.log_level_filter = QComboBox()
        self.log_level_filter.addItem("全部级别", "ALL")
        self.log_level_filter.addItem("仅警告与错误 (WARNING+)", "WARNING+")
        self.log_level_filter.addItem("仅错误 (ERROR)", "ERROR")
        self.log_level_filter.addItem("普通信息 (INFO)", "INFO")
        self.log_level_filter.currentIndexChanged.connect(self.refresh_runtime_log)

        self.log_search_edit = QLineEdit()
        self.log_search_edit.setPlaceholderText("搜索关键词、模块名、文件路径或异常堆栈…")
        self.log_search_edit.textChanged.connect(self.refresh_runtime_log)

        self.log_auto_refresh_check = QCheckBox("自动刷新")
        self.log_auto_refresh_check.setChecked(True)
        self.log_auto_refresh_check.toggled.connect(self._sync_log_timer_state)

        self.log_count_label = QLabel("共 0 条")
        self.log_count_label.setObjectName("PageSubtitle")

        filter_row.addWidget(QLabel("级别:"))
        filter_row.addWidget(self.log_level_filter)
        filter_row.addWidget(self.log_search_edit, 1)
        filter_row.addWidget(self.log_auto_refresh_check)
        filter_row.addWidget(self.log_count_label)
        layout.addLayout(filter_row)

        self.runtime_log_view = QPlainTextEdit()
        self.runtime_log_view.setReadOnly(True)
        self.runtime_log_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        mono_font = QFont("Consolas", 9)
        mono_font.setStyleHint(QFont.StyleHint.Monospace)
        self.runtime_log_view.setFont(mono_font)
        self.runtime_log_view.setStyleSheet(
            "QPlainTextEdit { background-color: #FFFFFF; border: 1px solid #E2E8F0; "
            "border-radius: 8px; padding: 8px; color: #1E293B; }"
        )
        self._log_highlighter = _LogSyntaxHighlighter(self.runtime_log_view.document())
        layout.addWidget(self.runtime_log_view, 1)
        return page

    def _sync_log_timer_state(self) -> None:
        on_log_page = self.stack.currentIndex() == 3
        if on_log_page and self.log_auto_refresh_check.isChecked():
            if not self._log_refresh_timer.isActive():
                self._log_refresh_timer.start()
        elif self._log_refresh_timer.isActive():
            self._log_refresh_timer.stop()

    def refresh_runtime_log(self) -> None:
        level = str(self.log_level_filter.currentData() or "ALL")
        keyword = self.log_search_edit.text()
        entries = read_runtime_log_entries(
            self.runtime_log_path, level=level, keyword=keyword, max_entries=1000
        )
        self.log_count_label.setText(f"共 {len(entries)} 条")
        text = "\n".join(entries) if entries else "（当前筛选条件下暂无日志记录）"
        sb = self.runtime_log_view.verticalScrollBar()
        at_bottom = sb.value() >= max(0, sb.maximum() - 4)
        self.runtime_log_view.setPlainText(text)
        if at_bottom:
            sb.setValue(sb.maximum())

    def _open_runtime_log_dir(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.runtime_log_path.parent)))

    def _export_runtime_log(self) -> None:
        default_name = str(self.runtime_log_path.parent / "syncpulse_runtime_export.log")
        dest, _ = QFileDialog.getSaveFileName(
            self, "导出运行日志", default_name, "日志文件 (*.log *.txt)"
        )
        if not dest:
            return
        try:
            line_count = export_runtime_log(self.runtime_log_path, Path(dest))
        except OSError as exc:
            logger.error("导出运行日志失败: %s", exc)
            QMessageBox.critical(self, "导出失败", f"无法写入日志文件：{exc}")
            return
        QMessageBox.information(self, "导出成功", f"已导出 {line_count} 行运行日志至：\n{dest}")

    def _clear_runtime_log(self) -> None:
        reply = QMessageBox.question(
            self,
            "确认清空运行日志",
            "确定清空当前运行日志文件 syncpulse.log 吗？\n（不影响同步记录 history.json。）",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            clear_runtime_log(self.runtime_log_path)
            self.refresh_runtime_log()
        except OSError as exc:
            QMessageBox.critical(self, "清空失败", f"无法清空日志文件：{exc}")

    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(14)

        title = QLabel("设置")
        title.setObjectName("PageTitle")
        desc = QLabel("配置设备名称、局域网服务端口、配对码与默认安全删除策略。")
        desc.setObjectName("PageSubtitle")
        layout.addWidget(title)
        layout.addWidget(desc)

        card = QFrame()
        card.setObjectName("Card")
        form = QFormLayout(card)
        form.setContentsMargins(20, 18, 20, 18)
        form.setSpacing(12)

        self.set_device_name = QLineEdit()
        self.set_lan_enabled = QCheckBox("启动时自动开启局域网直连服务与自动发现")
        self.set_lan_port = QSpinBox()
        self.set_lan_port.setRange(1024, 65535)
        self.set_discovery_port = QSpinBox()
        self.set_discovery_port.setRange(1024, 65535)
        self.set_pin_edit = QLineEdit()
        self.set_pin_edit.setMaxLength(16)
        self.set_delete_combo = QComboBox()
        for key in ("trash", "backup", "permanent"):
            self.set_delete_combo.addItem(DELETE_POLICY_LABELS[key], key)

        form.addRow("本机设备名称:", self.set_device_name)
        form.addRow("局域网服务:", self.set_lan_enabled)
        form.addRow("HTTP 服务端口:", self.set_lan_port)
        form.addRow("UDP 发现端口:", self.set_discovery_port)
        form.addRow("配对码 (PIN):", self.set_pin_edit)
        form.addRow("默认删除策略:", self.set_delete_combo)

        btn_save = QPushButton("保存设置并应用")
        btn_save.setObjectName("PrimaryButton")
        btn_save.clicked.connect(self._save_settings)
        btn_row = QHBoxLayout()
        btn_row.addWidget(btn_save)
        btn_row.addStretch()
        form.addRow("", btn_row)

        layout.addWidget(card)
        layout.addStretch()
        return page

    def switch_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        for i, btn in enumerate(self._nav_buttons):
            btn.setProperty("active", i == index)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if index == 1:
            self.refresh_peers_table()
        elif index == 2:
            self.refresh_history()
        elif index == 3:
            self.refresh_runtime_log()
        self._sync_log_timer_state()

    def refresh_tasks(self) -> None:
        # Clear existing widgets except final stretch
        while self.tasks_list_layout.count() > 0:
            item = self.tasks_list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        tasks = self.task_store.list_tasks()
        if not tasks:
            empty = QFrame()
            empty.setObjectName("Card")
            el = QVBoxLayout(empty)
            el.setContentsMargins(32, 48, 32, 48)
            el.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl = QLabel("还没有创建同步任务")
            lbl.setStyleSheet("font-size: 16px; font-weight: 700; color: #334155;")
            sub = QLabel("点击右上角「+ 新建同步任务」，即可选择磁盘、目录、文件或局域网设备。")
            sub.setStyleSheet("color: #64748B;")
            cta = QPushButton("+ 立即创建第一个任务")
            cta.setObjectName("PrimaryButton")
            cta.clicked.connect(self.open_new_task_dialog)
            el.addWidget(lbl, alignment=Qt.AlignmentFlag.AlignCenter)
            el.addWidget(sub, alignment=Qt.AlignmentFlag.AlignCenter)
            el.addSpacing(10)
            el.addWidget(cta, alignment=Qt.AlignmentFlag.AlignCenter)
            self.tasks_list_layout.addWidget(empty)
        else:
            for task in tasks:
                card = TaskCard(task)
                card.sync_clicked.connect(self.open_diff_sync_dialog)
                card.preview_clicked.connect(self.open_diff_preview_dialog)
                card.history_clicked.connect(self.open_task_history)
                card.edit_clicked.connect(self.open_edit_task_dialog)
                card.delete_clicked.connect(self.delete_task)
                card.schedule_toggled.connect(self.toggle_task_schedule)
                self.tasks_list_layout.addWidget(card)

        self.tasks_list_layout.addStretch()

    def _rebuild_history_task_filter(self, all_entries: list[SyncHistoryEntry]) -> None:
        current = self.history_task_filter.currentData()
        seen: dict[str, str] = {}
        for task in self.task_store.list_tasks():
            seen[task.id] = task.name
        for entry in all_entries:
            seen.setdefault(entry.task_id, entry.task_name)

        self.history_task_filter.blockSignals(True)
        self.history_task_filter.clear()
        self.history_task_filter.addItem("全部任务", "")
        for tid, tname in seen.items():
            self.history_task_filter.addItem(tname, tid)
        idx = self.history_task_filter.findData(current)
        if idx >= 0:
            self.history_task_filter.setCurrentIndex(idx)
        self.history_task_filter.blockSignals(False)

    def refresh_history(self) -> None:
        entries = self.task_store.list_history()
        self._rebuild_history_task_filter(entries)
        self._apply_history_filter()

    def _apply_history_filter(self) -> None:
        task_id = str(self.history_task_filter.currentData() or "")
        status_filter = str(self.history_status_filter.currentData() or "all")
        keyword = self.history_search_edit.text().strip().lower()

        entries = self.task_store.list_history(task_id=task_id or None)
        filtered: list[SyncHistoryEntry] = []
        for entry in entries:
            if status_filter == "success" and (entry.cancelled or entry.errors):
                continue
            if status_filter == "error" and not entry.errors:
                continue
            if status_filter == "cancelled" and not entry.cancelled:
                continue
            if keyword:
                haystack = " ".join(
                    [
                        entry.task_name,
                        entry.left_label,
                        entry.right_label,
                        entry.summary,
                        " ".join(entry.errors),
                        " ".join(entry.notes),
                        " ".join(op.display_name for op in entry.operations[:200]),
                    ]
                ).lower()
                if keyword not in haystack:
                    continue
            filtered.append(entry)

        self._filtered_history = filtered
        self.history_count_label.setText(f"共 {len(filtered)} 条记录")
        self.logs_table.setRowCount(len(filtered))

        for row, entry in enumerate(filtered):
            self.logs_table.setItem(row, 0, QTableWidgetItem(format_iso_local(entry.finished_at)))
            self.logs_table.setItem(row, 1, QTableWidgetItem(entry.task_name))

            pair = f"{entry.left_label} ←→ {entry.right_label}" if (entry.left_label or entry.right_label) else "—"
            pair_item = QTableWidgetItem(pair)
            pair_item.setToolTip(pair)
            self.logs_table.setItem(row, 2, pair_item)

            sum_item = QTableWidgetItem(entry.summary)
            if entry.cancelled:
                sum_item.setForeground(QColor("#64748B"))
            elif entry.errors:
                sum_item.setForeground(QColor("#B91C1C"))
            else:
                sum_item.setForeground(QColor("#15803D"))
            sum_item.setToolTip(
                "; ".join(entry.errors + entry.notes) if (entry.errors or entry.notes) else entry.summary
            )
            self.logs_table.setItem(row, 3, sum_item)

            size_item = QTableWidgetItem(format_bytes(entry.bytes_transferred))
            size_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.logs_table.setItem(row, 4, size_item)

            trig = "定时" if entry.trigger == "scheduled" else "手动"
            detail_tag = f"{trig} · {len(entry.operations)} 条明细"
            self.logs_table.setItem(row, 5, QTableWidgetItem(detail_tag))

    def _open_selected_history_detail(self) -> None:
        row = self.logs_table.currentRow()
        if row < 0 or row >= len(self._filtered_history):
            QMessageBox.information(self, "提示", "请先选中一条同步记录（也可直接双击行查看详情）。")
            return
        self._open_history_detail_row(row)

    def _open_history_detail_row(self, row: int) -> None:
        if row < 0 or row >= len(self._filtered_history):
            return
        dlg = SyncRecordDetailDialog(self._filtered_history[row], parent=self)
        dlg.exec()

    def _export_history_csv(self) -> None:
        default_name = str(self.task_store.history_path.parent / "syncpulse_history.csv")
        dest, _ = QFileDialog.getSaveFileName(
            self, "导出同步记录为 CSV", default_name, "CSV 文件 (*.csv)"
        )
        if not dest:
            return
        task_id = str(self.history_task_filter.currentData() or "") or None
        try:
            count = self.task_store.export_history_csv(Path(dest), task_id=task_id)
        except OSError as exc:
            QMessageBox.critical(self, "导出失败", f"无法写入 CSV：{exc}")
            return
        QMessageBox.information(self, "导出成功", f"已导出 {count} 条同步记录至：\n{dest}")

    def _open_data_dir(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.task_store.history_path.parent)))

    def open_task_history(self, task_id: str) -> None:
        self.refresh_history()
        idx = self.history_task_filter.findData(task_id)
        if idx >= 0:
            self.history_task_filter.setCurrentIndex(idx)
        self.switch_page(2)

    def refresh_peers_table(self) -> None:
        peers = self.discovery.get_peers()
        self.peers_table.setRowCount(len(peers))
        for row, peer in enumerate(peers):
            self.peers_table.setItem(row, 0, QTableWidgetItem(peer.device_name))
            self.peers_table.setItem(row, 1, QTableWidgetItem(peer.host))
            self.peers_table.setItem(row, 2, QTableWidgetItem(str(peer.port)))
            self.peers_table.setItem(row, 3, QTableWidgetItem(f"v{peer.protocol_version}"))

    def _manual_refresh_peers(self) -> None:
        self.discovery.send_beacon_now()
        self.refresh_peers_table()

    def open_new_task_dialog(self) -> None:
        dlg = TaskEditorDialog(
            task=None,
            discovery=self.discovery,
            default_delete_policy=self.settings.default_delete_policy,
            parent=self,
        )
        if dlg.exec() == TaskEditorDialog.DialogCode.Accepted and dlg.saved_task is not None:
            self.task_store.upsert_task(dlg.saved_task)
            logger.info(
                "新建同步任务 | 名称=%s | 策略=%s",
                dlg.saved_task.name,
                dlg.saved_task.default_strategy,
            )
            self.refresh_tasks()

    def _guard_running_task(self, task_id: str) -> bool:
        existing = self._open_sync_dialogs.get(task_id)
        if existing is not None and existing.is_busy():
            QMessageBox.information(
                self, "任务运行中", "该任务正在扫描或同步中，请等待完成或取消后再操作。"
            )
            existing.showNormal()
            existing.raise_()
            existing.activateWindow()
            return True
        return False

    def open_edit_task_dialog(self, task_id: str) -> None:
        if self._guard_running_task(task_id):
            return
        task = self.task_store.get_task(task_id)
        if task is None:
            return
        dlg = TaskEditorDialog(
            task=task,
            discovery=self.discovery,
            default_delete_policy=self.settings.default_delete_policy,
            parent=self,
        )
        if dlg.exec() == TaskEditorDialog.DialogCode.Accepted and dlg.saved_task is not None:
            self.task_store.upsert_task(dlg.saved_task)
            logger.info(
                "更新同步任务 | 名称=%s | 策略=%s",
                dlg.saved_task.name,
                dlg.saved_task.default_strategy,
            )
            self.refresh_tasks()

    def delete_task(self, task_id: str) -> None:
        if self._guard_running_task(task_id):
            return
        task = self.task_store.get_task(task_id)
        if task is None:
            return
        reply = QMessageBox.question(
            self,
            "确认删除任务",
            f"确定删除任务「{task.name}」吗？\n（仅删除任务配置，不会删除任何磁盘文件。）",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.task_store.delete_task(task_id)
            logger.info("删除同步任务 | 名称=%s", task.name)
            self.refresh_tasks()

    def toggle_task_schedule(self, task_id: str) -> None:
        task = self.task_store.get_task(task_id)
        if task is None:
            return
        task.schedule_enabled = not task.schedule_enabled
        self.task_store.upsert_task(task)
        self.refresh_tasks()

    def open_diff_sync_dialog(
        self, task_id: str, confirm_fast_mirror: bool = True
    ) -> DiffSyncDialog | None:
        task = self.task_store.get_task(task_id)
        if task is None:
            return None
        existing = self._open_sync_dialogs.get(task.id)
        if existing is not None:
            existing.showNormal()
            existing.raise_()
            existing.activateWindow()
            return existing

        if task.default_strategy in ("mirror_left", "mirror_right"):
            if confirm_fast_mirror:
                dir_text = (
                    "左 → 右（以左侧为准）"
                    if task.default_strategy == "mirror_left"
                    else "右 → 左（以右侧为准）"
                )
                policy_text = DELETE_POLICY_LABELS.get(task.delete_policy, task.delete_policy)
                extra_warn = ""
                if should_scan_destination_full(
                    task.left, task.right, task.default_strategy, task.selected_paths or None
                ):
                    extra_warn = "\n注意：目标目录中不在已勾选列表里的旧存留文件/文件夹也将一并清理。"
                reply = QMessageBox.question(
                    self,
                    "确认直接镜像同步",
                    f"即将直接执行镜像同步「{task.name}」（{dir_text}，"
                    "仅按大小与时间快速比对，跳过哈希与预览）。\n"
                    f"目标端多余文件处理方式：{policy_text}。{extra_warn}\n\n确认立即开始吗？",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                )
                if reply != QMessageBox.StandardButton.Yes:
                    return None
            return self._launch_sync_window(task, fast_direct_mirror=True)

        return self._launch_sync_window(task, fast_direct_mirror=False)

    def open_diff_preview_dialog(self, task_id: str) -> DiffSyncDialog | None:
        task = self.task_store.get_task(task_id)
        if task is None:
            return None
        existing = self._open_sync_dialogs.get(task.id)
        if existing is not None:
            existing.showNormal()
            existing.raise_()
            existing.activateWindow()
            return existing
        return self._launch_sync_window(task, fast_direct_mirror=False)

    def _launch_sync_window(self, task: SyncTask, fast_direct_mirror: bool) -> DiffSyncDialog:
        logger.info(
            "打开同步窗口 | 任务=%s | 模式=%s",
            task.name,
            "直接镜像同步" if fast_direct_mirror else "差异对比与同步",
        )
        dlg = DiffSyncDialog(
            task=task,
            task_store=self.task_store,
            auto_scan=not fast_direct_mirror,
            fast_direct_mirror=fast_direct_mirror,
            parent=None,
        )
        dlg.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        dlg.setWindowModality(Qt.WindowModality.NonModal)
        dlg.setModal(False)
        dlg.sync_completed.connect(lambda _res: (self.refresh_tasks(), self.refresh_history()))
        dlg.window_closed.connect(lambda tid=task.id: self._on_sync_dialog_closed(tid))
        self._open_sync_dialogs[task.id] = dlg
        dlg.show()
        return dlg

    def _on_sync_dialog_closed(self, task_id: str) -> None:
        self._open_sync_dialogs.pop(task_id, None)
        self.refresh_tasks()
        self.refresh_history()

    def _run_scheduled_task(self, task: SyncTask) -> None:
        import threading

        def _bg() -> None:
            left_ep = create_endpoint(task.left)
            right_ep = create_endpoint(task.right)
            try:
                baseline = self.task_store.get_task_baseline(task.id)
                items, _warnings = compare_endpoints(
                    left_ep=left_ep,
                    right_ep=right_ep,
                    ignore_patterns=task.ignore_patterns,
                    compare_mode=task.compare_mode,
                    strategy=task.default_strategy,
                    selected_paths=task.selected_paths or None,
                    baseline_paths=baseline,
                    scan_destination_full=should_scan_destination_full(
                        task.left, task.right, task.default_strategy, task.selected_paths or None
                    ),
                )
                result = execute_diff_items(task=task, left_ep=left_ep, right_ep=right_ep, items=items)
                self.task_store.record_sync_result(task, result, trigger="scheduled")
                if result.success and not result.cancelled and not task.selected_paths:
                    after_items, _ = compare_endpoints(
                        left_ep=left_ep,
                        right_ep=right_ep,
                        ignore_patterns=task.ignore_patterns,
                        compare_mode=task.compare_mode,
                        strategy=task.default_strategy,
                        detect_moves=False,
                    )
                    if after_items and all(i.status == "identical" for i in after_items):
                        self.task_store.save_task_baseline(
                            task.id, [i.rel_path for i in after_items if not i.is_dir]
                        )
            except Exception as exc:
                logger.exception("定时同步异常 | 任务=%s | 错误=%s", task.name, exc)
                self.task_store.record_sync_failure(task, str(exc), trigger="scheduled")
            finally:
                left_ep.close()
                right_ep.close()
                self.scheduler.mark_task_finished(task.id)
                QTimer.singleShot(0, self.refresh_tasks)
                QTimer.singleShot(0, self.refresh_history)

        threading.Thread(target=_bg, name=f"SyncScheduled-{task.id[:6]}", daemon=True).start()

    def _apply_lan_service_state(self) -> None:
        if self.settings.lan_enabled:
            self.lan_server.requested_port = self.settings.lan_port
            self.lan_server.start()
            self.discovery.update_identity(self.settings.device_name, self.lan_server.actual_port)
            self.discovery.discovery_port = self.settings.discovery_port
            self.discovery.start()
        else:
            self.discovery.stop()
            self.lan_server.stop()
        self._update_lan_status_ui()

    def _toggle_lan_service(self) -> None:
        self.settings.lan_enabled = not self.lan_server.is_running
        self.config_store.save(self.settings)
        self._load_settings_into_form()
        self._apply_lan_service_state()

    def _update_lan_status_ui(self) -> None:
        ips = ", ".join(get_local_ips())
        self.lbl_local_ips.setText(ips)
        self.lbl_local_port.setText(str(self.lan_server.actual_port or self.settings.lan_port))
        self.lbl_local_pin.setText(self.settings.lan_token)

        if self.lan_server.is_running:
            port = self.lan_server.actual_port
            self.lan_service_badge.setText(f"运行中 (:{port})")
            self.lan_service_badge.setObjectName("BadgeGreen")
            self.home_lan_badge.setText(f"局域网在线 · {ips.split(',')[0].strip()}:{port}")
            self.home_lan_badge.setObjectName("BadgeGreen")
            self.btn_toggle_lan.setText("停止服务")
            self.sb_lan_label.setText(f"局域网已启动\n{ips.split(',')[0].strip()}:{port}\nPIN: {self.settings.lan_token}")
        else:
            self.lan_service_badge.setText("未启动")
            self.lan_service_badge.setObjectName("BadgeSlate")
            self.home_lan_badge.setText("局域网离线")
            self.home_lan_badge.setObjectName("BadgeSlate")
            self.btn_toggle_lan.setText("启动服务")
            self.sb_lan_label.setText("局域网服务未启动")

        for w in (self.lan_service_badge, self.home_lan_badge):
            w.style().unpolish(w)
            w.style().polish(w)

    def _copy_pin(self) -> None:
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self.settings.lan_token)
        QMessageBox.information(self, "已复制", f"配对码 {self.settings.lan_token} 已复制到剪贴板。")

    def _regenerate_pin(self) -> None:
        self.settings.lan_token = generate_pin()
        self.config_store.save(self.settings)
        self._load_settings_into_form()
        self._update_lan_status_ui()

    def _load_settings_into_form(self) -> None:
        self.set_device_name.setText(self.settings.device_name)
        self.set_lan_enabled.setChecked(self.settings.lan_enabled)
        self.set_lan_port.setValue(self.settings.lan_port)
        self.set_discovery_port.setValue(self.settings.discovery_port)
        self.set_pin_edit.setText(self.settings.lan_token)
        idx = self.set_delete_combo.findData(self.settings.default_delete_policy)
        if idx >= 0:
            self.set_delete_combo.setCurrentIndex(idx)

    def _save_settings(self) -> None:
        new_pin = self.set_pin_edit.text().strip()
        if not new_pin:
            QMessageBox.warning(self, "提示", "配对码不能为空。")
            return
        new_name = self.set_device_name.text().strip() or self.settings.device_name
        port_changed = (
            self.settings.lan_port != self.set_lan_port.value()
            or self.settings.discovery_port != self.set_discovery_port.value()
            or self.settings.lan_enabled != self.set_lan_enabled.isChecked()
        )
        self.settings.device_name = new_name
        self.settings.lan_enabled = self.set_lan_enabled.isChecked()
        self.settings.lan_port = self.set_lan_port.value()
        self.settings.discovery_port = self.set_discovery_port.value()
        self.settings.lan_token = new_pin
        self.settings.default_delete_policy = self.set_delete_combo.currentData()
        self.config_store.save(self.settings)

        if self._start_services_enabled and port_changed:
            self.discovery.stop()
            self.lan_server.stop()
            self._apply_lan_service_state()
        else:
            self.discovery.update_identity(self.settings.device_name, self.lan_server.actual_port)
            self._update_lan_status_ui()

        QMessageBox.information(self, "已保存", "设置已保存并生效。")

    def closeEvent(self, event) -> None:
        self._log_refresh_timer.stop()
        for dlg in list(self._open_sync_dialogs.values()):
            dlg.close()
        self._peer_timer.stop()
        self.scheduler.stop()
        self.discovery.stop()
        self.lan_server.stop()
        super().closeEvent(event)

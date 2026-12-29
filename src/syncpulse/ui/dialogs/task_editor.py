"""Dialog for creating or editing a SyncTask."""

from __future__ import annotations

from pathlib import PureWindowsPath

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from syncpulse.core.models import (
    DEFAULT_IGNORE_PATTERNS,
    SyncTask,
    normalize_selected_paths,
    normalize_windows_path,
)
from syncpulse.lan.discovery import LanDiscovery
from syncpulse.ui.theme import (
    COMPARE_MODE_LABELS,
    DELETE_POLICY_LABELS,
    STRATEGY_LABELS,
)
from syncpulse.ui.widgets.endpoint_picker import EndpointPickerWidget
from syncpulse.ui.widgets.selective_tree_dialog import SelectiveTreeDialog


class TaskEditorDialog(QDialog):
    """Create or edit a synchronization task."""

    def __init__(
        self,
        task: SyncTask | None = None,
        discovery: LanDiscovery | None = None,
        default_delete_policy: str = "trash",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._original_task = task
        self._discovery = discovery
        self._default_delete_policy = default_delete_policy
        self._selected_paths: list[str] = normalize_selected_paths(
            list(task.selected_paths) if task is not None else []
        )
        self.saved_task: SyncTask | None = None

        self.setWindowTitle("编辑同步任务" if task else "新建同步任务")
        self.resize(940, 740)
        self._build_ui()
        if task is not None:
            self._load_task(task)
        self._update_selection_banner()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("任务名称:"))
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("例如：D盘资料备份到移动硬盘 / 办公室电脑双向同步")
        name_row.addWidget(self.name_edit, 1)
        layout.addLayout(name_row)

        pickers_row = QHBoxLayout()
        pickers_row.setSpacing(12)
        self.left_picker = EndpointPickerWidget("左侧（端 A）", self._discovery)
        self.right_picker = EndpointPickerWidget("右侧（端 B）", self._discovery)
        self.left_picker.path_changed.connect(self._update_selection_banner)
        self.right_picker.path_changed.connect(self._update_selection_banner)
        pickers_row.addWidget(self.left_picker, 1)
        pickers_row.addWidget(self.right_picker, 1)
        layout.addLayout(pickers_row)

        # Selective sync bar
        sel_bar = QFrame()
        sel_bar.setObjectName("SubCard")
        sel_layout = QHBoxLayout(sel_bar)
        sel_layout.setContentsMargins(12, 8, 12, 8)
        sel_layout.setSpacing(10)

        self.selection_badge = QLabel("全部内容")
        self.selection_badge.setObjectName("BadgeSlate")
        self.selection_label = QLabel("")
        self.selection_label.setWordWrap(True)
        self.selection_label.setStyleSheet("color: #334155;")

        self.btn_pick_selected = QPushButton("勾选内容 / 目标目录…")
        self.btn_pick_selected.setObjectName("PrimaryButton")
        self.btn_pick_selected.clicked.connect(self._open_selective_picker)

        self.btn_clear_selected = QPushButton("清空勾选（同步全部）")
        self.btn_clear_selected.clicked.connect(self._clear_selected_paths)

        sel_layout.addWidget(self.selection_badge)
        sel_layout.addWidget(self.selection_label, 1)
        sel_layout.addWidget(self.btn_pick_selected)
        sel_layout.addWidget(self.btn_clear_selected)
        layout.addWidget(sel_bar)

        opts_group = QGroupBox("同步策略与安全设置")
        form = QFormLayout(opts_group)
        form.setSpacing(8)

        self.strategy_combo = QComboBox()
        for key in (
            "backup_left_to_right",
            "backup_right_to_left",
            "mirror_left",
            "mirror_right",
            "bidirectional_merge",
        ):
            self.strategy_combo.addItem(STRATEGY_LABELS[key], key)
        self.strategy_combo.currentIndexChanged.connect(self._update_selection_banner)
        form.addRow("默认策略:", self.strategy_combo)

        self.delete_combo = QComboBox()
        for key in ("trash", "backup", "permanent"):
            self.delete_combo.addItem(DELETE_POLICY_LABELS[key], key)
        idx = self.delete_combo.findData(self._default_delete_policy)
        if idx >= 0:
            self.delete_combo.setCurrentIndex(idx)
        form.addRow("删除方式:", self.delete_combo)

        self.compare_combo = QComboBox()
        for key in ("smart", "hash", "size_mtime"):
            self.compare_combo.addItem(COMPARE_MODE_LABELS[key], key)
        form.addRow("对比模式:", self.compare_combo)

        sched_row = QHBoxLayout()
        self.schedule_check = QCheckBox("启用定时自动同步")
        self.schedule_interval_spin = QSpinBox()
        self.schedule_interval_spin.setRange(1, 10080)
        self.schedule_interval_spin.setValue(60)
        self.schedule_interval_spin.setSuffix(" 分钟")
        sched_row.addWidget(self.schedule_check)
        sched_row.addSpacing(12)
        sched_row.addWidget(QLabel("间隔:"))
        sched_row.addWidget(self.schedule_interval_spin)
        sched_row.addStretch()
        form.addRow("定时同步:", sched_row)

        self.ignore_edit = QPlainTextEdit()
        self.ignore_edit.setFixedHeight(78)
        self.ignore_edit.setPlainText("\n".join(DEFAULT_IGNORE_PATTERNS))
        self.ignore_edit.setPlaceholderText("每行一个忽略规则，例如 *.tmp、node_modules")
        form.addRow("忽略规则:", self.ignore_edit)

        layout.addWidget(opts_group)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton("保存任务")
        btn_save.setObjectName("PrimaryButton")
        btn_save.clicked.connect(self._on_save)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_save)
        layout.addLayout(btn_row)

    def _load_task(self, task: SyncTask) -> None:
        self.name_edit.setText(task.name)
        self.left_picker.set_config(task.left)
        self.right_picker.set_config(task.right)
        idx = self.strategy_combo.findData(task.default_strategy)
        if idx >= 0:
            self.strategy_combo.setCurrentIndex(idx)
        idx = self.delete_combo.findData(task.delete_policy)
        if idx >= 0:
            self.delete_combo.setCurrentIndex(idx)
        idx = self.compare_combo.findData(task.compare_mode)
        if idx >= 0:
            self.compare_combo.setCurrentIndex(idx)
        self.schedule_check.setChecked(task.schedule_enabled)
        self.schedule_interval_spin.setValue(task.schedule_interval_minutes)
        self.ignore_edit.setPlainText("\n".join(task.ignore_patterns))
        self._selected_paths = normalize_selected_paths(list(task.selected_paths))
        self._update_selection_banner()

    def _update_selection_banner(self) -> None:
        left_cfg = self.left_picker.get_config()
        right_cfg = self.right_picker.get_config()
        is_single_file = left_cfg.target_kind == "file" and right_cfg.target_kind == "file"
        has_drive = left_cfg.target_kind == "drive" or right_cfg.target_kind == "drive"

        self.btn_pick_selected.setEnabled(not is_single_file)
        self.btn_clear_selected.setEnabled(not is_single_file and bool(self._selected_paths))

        if is_single_file:
            badge_text, badge_obj = "单文件模式", "BadgeSlate"
            desc = "当前为单文件同步，无需勾选子内容。"
        elif self._selected_paths:
            preview = "、".join(self._selected_paths[:4])
            if len(self._selected_paths) > 4:
                preview += f" 等共 {len(self._selected_paths)} 项"
            badge_text, badge_obj = f"局部勾选 · {len(self._selected_paths)} 项", "BadgeGreen"
            desc = f"仅同步以下已勾选项（未勾选的不同步）：{preview}"
        elif has_drive:
            badge_text, badge_obj = "待勾选范围", "BadgeAmber"
            desc = (
                "已选择整块磁盘：建议点击「勾选内容 / 目标目录…」"
                "分别勾选同步内容并指定目标磁盘中的目录，避免同步全盘。"
            )
        else:
            badge_text, badge_obj = "全部内容", "BadgeSlate"
            desc = (
                "当前同步目录内全部内容（也可点击「勾选内容 / 目标目录…」"
                "分别勾选子项或指定目标目录）。"
            )

        self.selection_badge.setText(badge_text)
        self.selection_badge.setObjectName(badge_obj)
        self.selection_badge.style().unpolish(self.selection_badge)
        self.selection_badge.style().polish(self.selection_badge)
        self.selection_label.setText(desc)

    def _open_selective_picker(self) -> None:
        left_cfg = self.left_picker.get_config()
        right_cfg = self.right_picker.get_config()
        strategy = self.strategy_combo.currentData()

        if not left_cfg.path and not right_cfg.path:
            QMessageBox.warning(self, "提示", "请先在左侧或右侧选择磁盘或目录路径。")
            return
        if left_cfg.target_kind == "file" and right_cfg.target_kind == "file":
            return

        if strategy in ("backup_right_to_left", "mirror_right"):
            if right_cfg.endpoint_type == "lan" and (
                not right_cfg.peer_host or not right_cfg.peer_token
            ):
                QMessageBox.warning(self, "提示", "请先填写右侧局域网设备的 IP 和配对码（PIN）。")
                return
            left_opt = (
                left_cfg
                if (
                    left_cfg.path
                    and (
                        left_cfg.endpoint_type != "lan"
                        or (left_cfg.peer_host and left_cfg.peer_token)
                    )
                )
                else left_cfg.model_copy(update={"path": ""})
            )
            right_opt = right_cfg if right_cfg.path else None
        else:
            if left_cfg.endpoint_type == "lan" and (
                not left_cfg.peer_host or not left_cfg.peer_token
            ):
                QMessageBox.warning(self, "提示", "请先填写左侧局域网设备的 IP 和配对码（PIN）。")
                return
            left_opt = left_cfg if left_cfg.path else right_cfg
            if right_cfg.endpoint_type == "lan" and (
                not right_cfg.peer_host or not right_cfg.peer_token
            ):
                right_opt = None
            else:
                right_opt = right_cfg if (right_cfg.path and left_cfg.path) else None

        dlg = SelectiveTreeDialog(
            left_cfg=left_opt,
            right_cfg=right_opt,
            initial_selected=self._selected_paths,
            strategy=strategy,
            parent=self,
        )
        if dlg.exec() == SelectiveTreeDialog.DialogCode.Accepted:
            self._selected_paths = normalize_selected_paths(dlg.selected_paths)
            orig_right = normalize_windows_path(right_cfg.path) if right_cfg.path else ""
            if dlg.right_target_path and (
                dlg.right_target_path.lower() != orig_right.lower()
                or dlg.right_target_kind != right_cfg.target_kind
            ):
                self.right_picker.set_path_and_kind(dlg.right_target_path, dlg.right_target_kind)
            orig_left = normalize_windows_path(left_cfg.path) if left_cfg.path else ""
            if dlg.left_target_path and (
                dlg.left_target_path.lower() != orig_left.lower()
                or dlg.left_target_kind != left_cfg.target_kind
            ):
                self.left_picker.set_path_and_kind(dlg.left_target_path, dlg.left_target_kind)
            self._update_selection_banner()

    def _clear_selected_paths(self) -> None:
        self._selected_paths = []
        self._update_selection_banner()

    def _on_save(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "校验未通过", "请输入任务名称。")
            return

        left_err = self.left_picker.validate()
        if left_err:
            QMessageBox.warning(self, "左侧端点无效", left_err)
            return
        right_err = self.right_picker.validate()
        if right_err:
            QMessageBox.warning(self, "右侧端点无效", right_err)
            return

        left_cfg = self.left_picker.get_config()
        right_cfg = self.right_picker.get_config()

        if (
            left_cfg.endpoint_type == right_cfg.endpoint_type
            and left_cfg.peer_host == right_cfg.peer_host
            and left_cfg.peer_port == right_cfg.peer_port
            and left_cfg.path.lower() == right_cfg.path.lower()
        ):
            QMessageBox.warning(self, "校验未通过", "左侧与右侧不能指向完全相同的路径。")
            return

        # Handle file vs directory mismatch gently
        if (left_cfg.target_kind == "file") != (right_cfg.target_kind == "file"):
            file_side = left_cfg if left_cfg.target_kind == "file" else right_cfg
            dir_side = right_cfg if left_cfg.target_kind == "file" else left_cfg
            file_name = PureWindowsPath(file_side.path).name
            suggested = normalize_windows_path(str(PureWindowsPath(dir_side.path) / file_name))
            answer = QMessageBox.question(
                self,
                "单文件与目录匹配提示",
                f"一侧选择了文件「{file_name}」，另一侧选择了目录。\n"
                f"是否自动将另一侧调整为对应目标文件：\n{suggested} ？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer == QMessageBox.StandardButton.Yes:
                dir_side.path = suggested
                dir_side.target_kind = "file"
            else:
                return

        # Safety guard: confirm before creating a whole-drive task with no selection filter
        if (
            (left_cfg.target_kind == "drive" or right_cfg.target_kind == "drive")
            and not self._selected_paths
        ):
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle("确认同步范围")
            box.setText(
                "你选择了整个磁盘，但尚未勾选要同步的子文件夹或文件。\n"
                "建议先勾选需要的项，避免把整个磁盘的数据全部同步或镜像删除。"
            )
            btn_pick = box.addButton("去勾选（推荐）", QMessageBox.ButtonRole.AcceptRole)
            btn_all = box.addButton("确认同步全盘", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            clicked = box.clickedButton()
            if clicked == btn_pick:
                self._open_selective_picker()
                return
            if clicked != btn_all:
                return

        patterns = [
            line.strip()
            for line in self.ignore_edit.toPlainText().splitlines()
            if line.strip()
        ]
        selected_paths = (
            []
            if (left_cfg.target_kind == "file" and right_cfg.target_kind == "file")
            else normalize_selected_paths(self._selected_paths)
        )

        if self._original_task is not None:
            task = self._original_task.model_copy(
                update={
                    "name": name,
                    "left": left_cfg,
                    "right": right_cfg,
                    "default_strategy": self.strategy_combo.currentData(),
                    "delete_policy": self.delete_combo.currentData(),
                    "compare_mode": self.compare_combo.currentData(),
                    "ignore_patterns": patterns,
                    "selected_paths": selected_paths,
                    "schedule_enabled": self.schedule_check.isChecked(),
                    "schedule_interval_minutes": self.schedule_interval_spin.value(),
                }
            )
        else:
            task = SyncTask(
                name=name,
                left=left_cfg,
                right=right_cfg,
                default_strategy=self.strategy_combo.currentData(),
                delete_policy=self.delete_combo.currentData(),
                compare_mode=self.compare_combo.currentData(),
                ignore_patterns=patterns,
                selected_paths=selected_paths,
                schedule_enabled=self.schedule_check.isChecked(),
                schedule_interval_minutes=self.schedule_interval_spin.value(),
            )

        self.saved_task = task
        self.accept()

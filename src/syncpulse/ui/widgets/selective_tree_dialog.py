"""Independent dual-pane selective sync & target directory picker dialog."""

from __future__ import annotations

from pathlib import PureWindowsPath
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from syncpulse.core.endpoints import SyncEndpoint, create_endpoint
from syncpulse.core.models import (
    DEFAULT_DRIVE_IGNORES,
    EndpointConfig,
    SyncStrategy,
    TargetKind,
    normalize_selected_paths,
    normalize_windows_path,
)
from syncpulse.core.scanner import ALWAYS_IGNORED_NAMES, matches_ignore
from syncpulse.ui.theme import format_bytes

_ROLE_REL_PATH = Qt.ItemDataRole.UserRole + 1
_ROLE_IS_DIR = Qt.ItemDataRole.UserRole + 2
_ROLE_LOADED = Qt.ItemDataRole.UserRole + 3
_ROLE_PLACEHOLDER = Qt.ItemDataRole.UserRole + 4
_ROLE_FULL_PATH = Qt.ItemDataRole.UserRole + 5

_WIN_FORBIDDEN_CHARS = set('<>:"/\\|?*')


def _join_root(root_path: str, rel_path: str) -> str:
    if not rel_path:
        return normalize_windows_path(root_path)
    parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
    return normalize_windows_path(str(PureWindowsPath(root_path).joinpath(*parts)))


def _is_drive_root(path: str) -> bool:
    norm = normalize_windows_path(path)
    return len(norm) == 3 and norm[0].isalpha() and norm[1:] == ":\\"


def _parent_dir(path: str) -> str | None:
    norm = normalize_windows_path(path)
    if not norm:
        return None
    p = PureWindowsPath(norm)
    parent = p.parent
    if str(parent) == str(p):
        return None
    return normalize_windows_path(str(parent))


def _validate_new_folder_name(name: str) -> str | None:
    stripped = name.strip()
    if not stripped:
        return "文件夹名称不能为空。"
    if stripped in (".", ".."):
        return "文件夹名称不能为 . 或 .. 。"
    if any(ch in _WIN_FORBIDDEN_CHARS for ch in stripped):
        return '文件夹名称不能包含以下字符：< > : " / \\ | ? *'
    if name.endswith((".", " ")) or stripped.endswith("."):
        return "文件夹名称不能以空格或句点结尾。"
    return None


def _display_node_label(path: str) -> str:
    norm = normalize_windows_path(path)
    if _is_drive_root(norm):
        return f"{norm} (磁盘根目录)"
    name = PureWindowsPath(norm).name
    return name if name else norm


def _compute_initial_browse_root(path: str) -> str:
    """Open shallow drive folders at their drive root so sibling folders stay visible."""
    norm = normalize_windows_path(path)
    if not norm:
        return ""
    p = PureWindowsPath(norm)
    anchor = normalize_windows_path(p.anchor) if p.anchor else ""
    if anchor and _is_drive_root(anchor):
        try:
            rel_parts = p.relative_to(PureWindowsPath(anchor)).parts
        except ValueError:
            return norm
        if len(rel_parts) <= 2:
            return anchor
    return norm


class _TriStateSelectAllCheckBox(QCheckBox):
    """Tri-state display checkbox whose clicks cleanly toggle Checked <-> Unchecked."""

    def __init__(self, text: str, parent=None) -> None:
        super().__init__(text, parent)
        self.setTristate(True)

    def nextCheckState(self) -> None:
        if self.checkState() == Qt.CheckState.Checked:
            self.setCheckState(Qt.CheckState.Unchecked)
        else:
            self.setCheckState(Qt.CheckState.Checked)


class _SourceCheckPane(QFrame):
    """Independent single-side lazy-loading checkable tree with framed Select-All bar."""

    selection_changed = Signal()
    item_toggled = Signal(str, int)

    def __init__(
        self,
        badge_text: str,
        badge_object_name: str,
        cfg: EndpointConfig,
        initial_selected: list[str] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self._cfg = cfg
        self._ep: SyncEndpoint | None = create_endpoint(cfg) if cfg.path else None
        self._initial_selected = normalize_selected_paths(initial_selected or [])
        self._initial_lower = [p.lower() for p in self._initial_selected]
        self._ignore_drive_root = cfg.target_kind == "drive"
        self._updating_checks = False
        self._warnings: list[str] = []

        self._build_ui(badge_text, badge_object_name)
        self._load_root()
        self._expand_initial_ancestors()
        self._sync_ui_state()

    def _build_ui(self, badge_text: str, badge_object_name: str) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        # Header row: badge + count badge
        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(8)
        role_badge = QLabel(badge_text)
        role_badge.setObjectName(badge_object_name)
        self.count_badge = QLabel("已勾选 0 项")
        self.count_badge.setObjectName("BadgeSlate")
        hdr_row.addWidget(role_badge)
        hdr_row.addStretch()
        hdr_row.addWidget(self.count_badge)
        layout.addLayout(hdr_row)

        # Root path readout
        root_label = QLabel(f"当前路径：{self._cfg.display_label()}")
        root_label.setStyleSheet("color: #334155; font-weight: 500;")
        root_label.setWordWrap(True)
        layout.addWidget(root_label)

        # Warning banner (hidden unless endpoint read fails)
        self.warning_frame = QFrame()
        self.warning_frame.setObjectName("WarningBanner")
        wl = QHBoxLayout(self.warning_frame)
        wl.setContentsMargins(10, 5, 10, 5)
        self.warning_label = QLabel("")
        self.warning_label.setStyleSheet("color: #92400E; font-size: 12px;")
        self.warning_label.setWordWrap(True)
        wl.addWidget(self.warning_label)
        self.warning_frame.setVisible(False)
        layout.addWidget(self.warning_frame)

        # Search input
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("按名称筛选当前端已加载项…")
        self.search_edit.textChanged.connect(self._apply_filter)
        layout.addWidget(self.search_edit)

        # Framed container: Select-All bar integrated right above the tree
        tree_container = QFrame()
        tree_container.setObjectName("TreeContainer")
        tc_layout = QVBoxLayout(tree_container)
        tc_layout.setContentsMargins(0, 0, 0, 0)
        tc_layout.setSpacing(0)

        select_bar = QFrame()
        select_bar.setObjectName("TreeSelectAllBar")
        sb_layout = QHBoxLayout(select_bar)
        sb_layout.setContentsMargins(10, 7, 10, 7)
        sb_layout.setSpacing(8)
        self.select_all_checkbox = _TriStateSelectAllCheckBox("全选（当前端全部内容）")
        self.select_all_checkbox.setObjectName("SelectAllCheckBox")
        self.select_all_checkbox.clicked.connect(self._on_select_all_clicked)
        hint_lbl = QLabel("展开可勾选子项")
        hint_lbl.setStyleSheet("color: #64748B; font-size: 11px;")
        sb_layout.addWidget(self.select_all_checkbox)
        sb_layout.addStretch()
        sb_layout.addWidget(hint_lbl)
        tc_layout.addWidget(select_bar)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["名称（勾选即同步）", "类型", "大小"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        hdr_view = self.tree.header()
        hdr_view.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr_view.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr_view.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemExpanded.connect(self._on_item_expanded)
        self.tree.itemChanged.connect(self._on_item_changed)
        tc_layout.addWidget(self.tree, 1)

        layout.addWidget(tree_container, 1)

    def _fetch_children(self, rel_dir: str) -> list[dict[str, Any]]:
        if self._ep is None or not self._cfg.path or self._cfg.target_kind == "file":
            return []
        target = _join_root(self._cfg.path, rel_dir)
        try:
            raw_items = self._ep.list_children(target)
        except FileNotFoundError:
            return []
        except Exception as exc:
            msg = f"无法读取 {target}: {exc}"
            if msg not in self._warnings:
                self._warnings.append(msg)
            self.warning_label.setText("；".join(self._warnings[:2]))
            self.warning_frame.setVisible(True)
            return []

        ignore_pats = list(ALWAYS_IGNORED_NAMES)
        if self._ignore_drive_root and not rel_dir:
            ignore_pats = list(DEFAULT_DRIVE_IGNORES) + ignore_pats

        rows: list[dict[str, Any]] = []
        for item in raw_items:
            name = str(item.get("name", ""))
            rel = f"{rel_dir}/{name}" if rel_dir else name
            if matches_ignore(rel, name, ignore_pats):
                continue
            rows.append(
                {
                    "name": name,
                    "rel_path": rel,
                    "is_dir": bool(item.get("is_dir")),
                    "size": int(item.get("size", 0)),
                }
            )
        rows.sort(key=lambda r: (not r["is_dir"], r["name"].lower()))
        return rows

    def _initial_state_for(self, rel_path: str) -> Qt.CheckState:
        rel_l = rel_path.lower()
        for sel_l in self._initial_lower:
            if rel_l == sel_l or rel_l.startswith(f"{sel_l}/"):
                return Qt.CheckState.Checked
        for sel_l in self._initial_lower:
            if sel_l.startswith(f"{rel_l}/"):
                return Qt.CheckState.PartiallyChecked
        return Qt.CheckState.Unchecked

    def _create_tree_item(
        self,
        entry: dict[str, Any],
        inherited_state: Qt.CheckState | None = None,
    ) -> QTreeWidgetItem:
        is_dir = bool(entry["is_dir"])
        rel_path = str(entry["rel_path"])
        type_text = "文件夹" if is_dir else "文件"
        size_text = "—" if is_dir else format_bytes(entry["size"])

        node = QTreeWidgetItem([entry["name"], type_text, size_text])
        node.setData(0, _ROLE_REL_PATH, rel_path)
        node.setData(0, _ROLE_IS_DIR, is_dir)
        node.setData(0, _ROLE_LOADED, not is_dir)
        node.setFlags(
            node.flags()
            | Qt.ItemFlag.ItemIsUserCheckable
            | Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsSelectable
        )
        state = inherited_state if inherited_state is not None else self._initial_state_for(rel_path)
        node.setCheckState(0, state)
        if is_dir:
            placeholder = QTreeWidgetItem(["正在加载…"])
            placeholder.setData(0, _ROLE_PLACEHOLDER, True)
            node.addChild(placeholder)
        return node

    def _load_root(self) -> None:
        self._updating_checks = True
        try:
            self.tree.clear()
            for entry in self._fetch_children(""):
                self.tree.addTopLevelItem(self._create_tree_item(entry))
        finally:
            self._updating_checks = False

    def _ensure_loaded(self, item: QTreeWidgetItem) -> None:
        if not item.data(0, _ROLE_IS_DIR) or item.data(0, _ROLE_LOADED):
            return
        rel_dir = str(item.data(0, _ROLE_REL_PATH) or "")
        parent_state = item.checkState(0)

        self._updating_checks = True
        try:
            while item.childCount() > 0:
                item.removeChild(item.child(0))
            for entry in self._fetch_children(rel_dir):
                if parent_state == Qt.CheckState.Checked:
                    child_state = Qt.CheckState.Checked
                elif parent_state == Qt.CheckState.Unchecked:
                    child_state = Qt.CheckState.Unchecked
                else:
                    child_state = self._initial_state_for(str(entry["rel_path"]))
                item.addChild(self._create_tree_item(entry, inherited_state=child_state))
            item.setData(0, _ROLE_LOADED, True)
        finally:
            self._updating_checks = False

    def _expand_initial_ancestors(self) -> None:
        for sel in self._initial_selected:
            parts = sel.split("/")
            if len(parts) <= 1:
                continue
            current_list = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
            for depth in range(len(parts) - 1):
                target_l = parts[depth].lower()
                matched: QTreeWidgetItem | None = None
                for node in current_list:
                    if node is not None and node.text(0).lower() == target_l:
                        matched = node
                        break
                if matched is None:
                    break
                self._ensure_loaded(matched)
                matched.setExpanded(True)
                current_list = [matched.child(i) for i in range(matched.childCount())]

    def _on_item_expanded(self, item: QTreeWidgetItem) -> None:
        self._ensure_loaded(item)

    def _set_descendants_state(self, item: QTreeWidgetItem, state: Qt.CheckState) -> None:
        for i in range(item.childCount()):
            child = item.child(i)
            if child.data(0, _ROLE_PLACEHOLDER):
                continue
            child.setCheckState(0, state)
            if child.data(0, _ROLE_LOADED):
                self._set_descendants_state(child, state)

    def _recalc_ancestors(self, item: QTreeWidgetItem) -> None:
        parent = item.parent()
        while parent is not None:
            checked = 0
            partial = 0
            total = 0
            for i in range(parent.childCount()):
                child = parent.child(i)
                if child.data(0, _ROLE_PLACEHOLDER):
                    continue
                total += 1
                cs = child.checkState(0)
                if cs == Qt.CheckState.Checked:
                    checked += 1
                elif cs == Qt.CheckState.PartiallyChecked:
                    partial += 1
            if total == 0:
                break
            if checked == total:
                parent.setCheckState(0, Qt.CheckState.Checked)
            elif checked == 0 and partial == 0:
                parent.setCheckState(0, Qt.CheckState.Unchecked)
            else:
                parent.setCheckState(0, Qt.CheckState.PartiallyChecked)
            parent = parent.parent()

    def _sync_select_all_checkbox(self) -> None:
        checked = 0
        partial = 0
        total = 0
        for i in range(self.tree.topLevelItemCount()):
            node = self.tree.topLevelItem(i)
            if node is None or node.data(0, _ROLE_PLACEHOLDER):
                continue
            total += 1
            cs = node.checkState(0)
            if cs == Qt.CheckState.Checked:
                checked += 1
            elif cs == Qt.CheckState.PartiallyChecked:
                partial += 1

        self.select_all_checkbox.blockSignals(True)
        try:
            if total == 0:
                self.select_all_checkbox.setEnabled(False)
                self.select_all_checkbox.setCheckState(Qt.CheckState.Unchecked)
            else:
                self.select_all_checkbox.setEnabled(True)
                if checked == total:
                    self.select_all_checkbox.setCheckState(Qt.CheckState.Checked)
                elif checked == 0 and partial == 0:
                    self.select_all_checkbox.setCheckState(Qt.CheckState.Unchecked)
                else:
                    self.select_all_checkbox.setCheckState(Qt.CheckState.PartiallyChecked)
        finally:
            self.select_all_checkbox.blockSignals(False)

    def _sync_ui_state(self) -> None:
        self._sync_select_all_checkbox()
        count = len(self.get_selected_paths())
        self.count_badge.setText(f"已勾选 {count} 项")
        self.count_badge.setObjectName("BadgeGreen" if count > 0 else "BadgeSlate")
        self.count_badge.style().unpolish(self.count_badge)
        self.count_badge.style().polish(self.count_badge)

    def _on_select_all_clicked(self) -> None:
        target_state = (
            Qt.CheckState.Checked
            if self.select_all_checkbox.checkState() == Qt.CheckState.Checked
            else Qt.CheckState.Unchecked
        )
        self._updating_checks = True
        try:
            for i in range(self.tree.topLevelItemCount()):
                node = self.tree.topLevelItem(i)
                if node is None or node.data(0, _ROLE_PLACEHOLDER):
                    continue
                node.setCheckState(0, target_state)
                if node.data(0, _ROLE_LOADED):
                    self._set_descendants_state(node, target_state)
        finally:
            self._updating_checks = False
        self._sync_ui_state()
        self.selection_changed.emit()

    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._updating_checks or column != 0 or item.data(0, _ROLE_PLACEHOLDER):
            return
        state = item.checkState(0)
        if state == Qt.CheckState.PartiallyChecked:
            return
        self._updating_checks = True
        try:
            if item.data(0, _ROLE_IS_DIR) and item.data(0, _ROLE_LOADED):
                self._set_descendants_state(item, state)
            self._recalc_ancestors(item)
        finally:
            self._updating_checks = False
        self._sync_ui_state()
        rel_path = str(item.data(0, _ROLE_REL_PATH) or "")
        if rel_path:
            self.item_toggled.emit(rel_path, state.value)
        self.selection_changed.emit()

    def set_path_checked(self, rel_path: str, state: Qt.CheckState) -> None:
        """Mirror a check toggle onto a matching loaded node without re-emitting item_toggled."""
        target_l = rel_path.lower()

        def _find_node(node: QTreeWidgetItem) -> QTreeWidgetItem | None:
            if node.data(0, _ROLE_PLACEHOLDER):
                return None
            cur_rel = str(node.data(0, _ROLE_REL_PATH) or "")
            if cur_rel.lower() == target_l:
                return node
            if node.data(0, _ROLE_LOADED):
                for i in range(node.childCount()):
                    found = _find_node(node.child(i))
                    if found is not None:
                        return found
            return None

        matched: QTreeWidgetItem | None = None
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            if top is not None:
                matched = _find_node(top)
                if matched is not None:
                    break
        if matched is None or matched.checkState(0) == state:
            return

        self._updating_checks = True
        try:
            matched.setCheckState(0, state)
            if matched.data(0, _ROLE_IS_DIR) and matched.data(0, _ROLE_LOADED):
                self._set_descendants_state(matched, state)
            self._recalc_ancestors(matched)
        finally:
            self._updating_checks = False
        self._sync_ui_state()

    def _apply_filter(self, text: str) -> None:
        keyword = text.strip().lower()

        def _filter_node(node: QTreeWidgetItem) -> bool:
            if node.data(0, _ROLE_PLACEHOLDER):
                return True
            matched = not keyword or keyword in node.text(0).lower()
            child_matched = False
            if node.data(0, _ROLE_LOADED):
                for i in range(node.childCount()):
                    if _filter_node(node.child(i)):
                        child_matched = True
            visible = matched or child_matched
            node.setHidden(not visible)
            return visible

        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            if top is not None:
                _filter_node(top)

    def _collect_checked(self, node: QTreeWidgetItem, out: list[str]) -> None:
        if node.data(0, _ROLE_PLACEHOLDER):
            return
        state = node.checkState(0)
        rel_path = str(node.data(0, _ROLE_REL_PATH) or "")
        if state == Qt.CheckState.Checked:
            if rel_path:
                out.append(rel_path)
            return
        if state == Qt.CheckState.PartiallyChecked:
            if node.data(0, _ROLE_LOADED):
                for i in range(node.childCount()):
                    self._collect_checked(node.child(i), out)
            else:
                rel_l = rel_path.lower()
                for orig in self._initial_selected:
                    if orig.lower().startswith(f"{rel_l}/"):
                        out.append(orig)

    def get_selected_paths(self) -> list[str]:
        result: list[str] = []
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            if top is not None:
                self._collect_checked(top, result)
        return normalize_selected_paths(result)

    def close_endpoint(self) -> None:
        if self._ep is not None:
            self._ep.close()
            self._ep = None


class _TargetDirPane(QFrame):
    """Independent single-side checkable destination directory browser with drive switcher."""

    target_changed = Signal(str)

    def __init__(
        self,
        badge_text: str,
        badge_object_name: str,
        cfg: EndpointConfig,
        preferred_exclude_drive: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self._cfg = cfg
        self._updating_checks = False
        self._warnings: list[str] = []

        can_connect = cfg.endpoint_type == "local" or (
            cfg.endpoint_type == "lan" and bool(cfg.peer_host) and bool(cfg.peer_token)
        )
        self._ep: SyncEndpoint | None = create_endpoint(cfg) if can_connect else None
        self._drives: list[dict[str, Any]] = []
        if self._ep is not None:
            try:
                self._drives = self._ep.list_drives()
            except Exception:
                self._drives = []

        initial_root = normalize_windows_path(cfg.path)
        if cfg.target_kind == "file" and initial_root:
            parent_p = _parent_dir(initial_root)
            initial_root = parent_p if parent_p else initial_root

        if not initial_root and self._drives:
            excl_l = normalize_windows_path(preferred_exclude_drive).lower()
            chosen = ""
            for drv in self._drives:
                d_path = normalize_windows_path(str(drv.get("path", "")))
                if d_path and d_path.lower() != excl_l:
                    chosen = d_path
                    break
            if not chosen:
                chosen = normalize_windows_path(str(self._drives[0].get("path", "")))
            self.selected_path = chosen
            self._browse_root = chosen
        else:
            self.selected_path = initial_root
            self._browse_root = _compute_initial_browse_root(initial_root)

        self._build_ui(badge_text, badge_object_name)
        self._reload_tree(select_path=self.selected_path)

    def _build_ui(self, badge_text: str, badge_object_name: str) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        # Header row: badge + Up + New Folder
        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(6)
        role_badge = QLabel(badge_text)
        role_badge.setObjectName(badge_object_name)
        self.btn_up = QPushButton("上级目录")
        self.btn_up.clicked.connect(self._go_up)
        self.btn_new_folder = QPushButton("新建文件夹…")
        self.btn_new_folder.clicked.connect(self._prompt_new_folder)
        hdr_row.addWidget(role_badge)
        hdr_row.addStretch()
        hdr_row.addWidget(self.btn_up)
        hdr_row.addWidget(self.btn_new_folder)
        layout.addLayout(hdr_row)

        # Drive switcher + current target path readout
        target_row = QHBoxLayout()
        target_row.setSpacing(6)
        self.drive_label = QLabel("磁盘:")
        self.drive_combo = QComboBox()
        self.drive_combo.setMinimumWidth(115)
        for drv in self._drives:
            d_path = normalize_windows_path(str(drv.get("path", "")))
            if not d_path:
                continue
            d_name = str(drv.get("name", d_path))
            self.drive_combo.addItem(d_name, d_path)
        self.drive_combo.currentIndexChanged.connect(self._on_drive_changed)
        has_drives = self.drive_combo.count() > 0
        self.drive_label.setVisible(has_drives)
        self.drive_combo.setVisible(has_drives)
        target_row.addWidget(self.drive_label)
        target_row.addWidget(self.drive_combo)

        target_row.addWidget(QLabel("目标目录:"))
        self.target_path_edit = QLineEdit()
        self.target_path_edit.setReadOnly(True)
        self.target_path_edit.setText(self.selected_path)
        self.target_path_edit.setToolTip(self.selected_path)
        target_row.addWidget(self.target_path_edit, 1)
        layout.addLayout(target_row)

        # Warning banner
        self.warning_frame = QFrame()
        self.warning_frame.setObjectName("WarningBanner")
        wl = QHBoxLayout(self.warning_frame)
        wl.setContentsMargins(10, 5, 10, 5)
        self.warning_label = QLabel("")
        self.warning_label.setStyleSheet("color: #92400E; font-size: 12px;")
        self.warning_label.setWordWrap(True)
        wl.addWidget(self.warning_label)
        self.warning_frame.setVisible(False)
        layout.addWidget(self.warning_frame)

        # Search input
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("筛选已加载的目标文件夹…")
        self.search_edit.textChanged.connect(self._apply_filter)
        layout.addWidget(self.search_edit)

        # Framed directory tree (single-choice checkable directories only)
        tree_container = QFrame()
        tree_container.setObjectName("TreeContainer")
        tc_layout = QVBoxLayout(tree_container)
        tc_layout.setContentsMargins(0, 0, 0, 0)
        tc_layout.setSpacing(0)

        bar = QFrame()
        bar.setObjectName("TreeSelectAllBar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(10, 7, 10, 7)
        bar_lbl = QLabel("勾选要同步到的目标目录（单选，仅显示文件夹）")
        bar_lbl.setStyleSheet("font-weight: 600; color: #334155;")
        bl.addWidget(bar_lbl)
        bl.addStretch()
        tc_layout.addWidget(bar)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels(["目录名称（勾选即选为目标）", "状态"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        hdr_view = self.tree.header()
        hdr_view.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr_view.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemExpanded.connect(self._on_item_expanded)
        self.tree.itemChanged.connect(self._on_item_changed)
        self.tree.itemDoubleClicked.connect(self._on_item_double_clicked)
        tc_layout.addWidget(self.tree, 1)

        layout.addWidget(tree_container, 1)

    def _fetch_subdirs(self, full_dir: str) -> list[dict[str, Any]]:
        if self._ep is None or not full_dir:
            return []
        try:
            raw_items = self._ep.list_children(full_dir)
        except FileNotFoundError:
            return []
        except Exception as exc:
            msg = f"无法读取 {full_dir}: {exc}"
            if msg not in self._warnings:
                self._warnings.append(msg)
            self.warning_label.setText("；".join(self._warnings[:2]))
            self.warning_frame.setVisible(True)
            return []

        ignore_pats = list(ALWAYS_IGNORED_NAMES)
        if _is_drive_root(full_dir):
            ignore_pats = list(DEFAULT_DRIVE_IGNORES) + ignore_pats

        dirs: list[dict[str, Any]] = []
        for item in raw_items:
            if not item.get("is_dir"):
                continue
            name = str(item.get("name", ""))
            if matches_ignore(name, name, ignore_pats):
                continue
            child_path = _join_root(full_dir, name)
            dirs.append({"name": name, "full_path": child_path})
        dirs.sort(key=lambda d: d["name"].lower())
        return dirs

    def _create_dir_node(self, name: str, full_path: str) -> QTreeWidgetItem:
        node = QTreeWidgetItem([name, ""])
        node.setData(0, _ROLE_FULL_PATH, normalize_windows_path(full_path))
        node.setData(0, _ROLE_IS_DIR, True)
        node.setData(0, _ROLE_LOADED, False)
        node.setFlags(
            node.flags()
            | Qt.ItemFlag.ItemIsUserCheckable
            | Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsSelectable
        )
        node.setCheckState(0, Qt.CheckState.Unchecked)
        placeholder = QTreeWidgetItem(["正在加载…"])
        placeholder.setData(0, _ROLE_PLACEHOLDER, True)
        node.addChild(placeholder)
        return node

    def _ensure_loaded(self, node: QTreeWidgetItem, force_reload: bool = False) -> None:
        if node.data(0, _ROLE_PLACEHOLDER):
            return
        if node.data(0, _ROLE_LOADED) and not force_reload:
            return
        prev = self._updating_checks
        self._updating_checks = True
        try:
            full_path = str(node.data(0, _ROLE_FULL_PATH) or "")
            while node.childCount() > 0:
                node.removeChild(node.child(0))
            for entry in self._fetch_subdirs(full_path):
                node.addChild(self._create_dir_node(entry["name"], entry["full_path"]))
            node.setData(0, _ROLE_LOADED, True)
        finally:
            self._updating_checks = prev

    def _sync_drive_combo(self, path: str) -> None:
        if self.drive_combo.count() == 0 or not path:
            return
        anchor = normalize_windows_path(PureWindowsPath(normalize_windows_path(path)).anchor)
        anchor_l = anchor.lower()
        self.drive_combo.blockSignals(True)
        try:
            for i in range(self.drive_combo.count()):
                data = normalize_windows_path(str(self.drive_combo.itemData(i) or ""))
                if data.lower() == anchor_l:
                    self.drive_combo.setCurrentIndex(i)
                    break
        finally:
            self.drive_combo.blockSignals(False)

    def _on_drive_changed(self, index: int) -> None:
        drive_path = normalize_windows_path(str(self.drive_combo.itemData(index) or ""))
        if drive_path:
            self.switch_drive(drive_path)

    def switch_drive(self, drive_path: str) -> None:
        """Switch the target directory browser to another disk root."""
        norm = normalize_windows_path(drive_path)
        if not norm:
            return
        self._browse_root = norm
        self.selected_path = norm
        self._reload_tree(select_path=norm)

    def _reload_tree(self, select_path: str) -> None:
        self._updating_checks = True
        try:
            self.tree.clear()
            if not self._browse_root:
                self.btn_up.setEnabled(False)
                return
            root_node = self._create_dir_node(
                _display_node_label(self._browse_root), self._browse_root
            )
            self.tree.addTopLevelItem(root_node)
            self._ensure_loaded(root_node, force_reload=True)
            root_node.setExpanded(True)

            target_node = self._expand_to_path(root_node, select_path) or root_node
            self._set_selected_node(target_node)
        finally:
            self._updating_checks = False
        self.btn_up.setEnabled(_parent_dir(self._browse_root) is not None)
        self.target_changed.emit(self.selected_path)

    def _expand_to_path(self, root_node: QTreeWidgetItem, target_path: str) -> QTreeWidgetItem | None:
        norm_root = normalize_windows_path(self._browse_root)
        norm_target = normalize_windows_path(target_path)
        if not norm_target:
            return root_node
        if norm_target.lower() == norm_root.lower():
            return root_node

        root_p = PureWindowsPath(norm_root)
        target_p = PureWindowsPath(norm_target)
        try:
            rel_parts = target_p.relative_to(root_p).parts
        except ValueError:
            return root_node

        cur = root_node
        for part in rel_parts:
            self._ensure_loaded(cur)
            cur.setExpanded(True)
            matched: QTreeWidgetItem | None = None
            for i in range(cur.childCount()):
                child = cur.child(i)
                if child.data(0, _ROLE_PLACEHOLDER):
                    continue
                if child.text(0).lower() == part.lower():
                    matched = child
                    break
            if matched is None:
                return cur
            cur = matched
        return cur

    def _clear_markers(self, node: QTreeWidgetItem) -> None:
        if node.data(0, _ROLE_PLACEHOLDER):
            return
        node.setText(1, "")
        node.setCheckState(0, Qt.CheckState.Unchecked)
        for i in range(node.childCount()):
            self._clear_markers(node.child(i))

    def _set_selected_node(self, node: QTreeWidgetItem) -> None:
        full_path = str(node.data(0, _ROLE_FULL_PATH) or "")
        if not full_path:
            return
        prev = self._updating_checks
        self._updating_checks = True
        try:
            self.selected_path = normalize_windows_path(full_path)
            self.target_path_edit.setText(self.selected_path)
            self.target_path_edit.setToolTip(self.selected_path)
            for i in range(self.tree.topLevelItemCount()):
                top = self.tree.topLevelItem(i)
                if top is not None:
                    self._clear_markers(top)
            node.setCheckState(0, Qt.CheckState.Checked)
            node.setText(1, "当前目标目录")
            node.setForeground(1, QColor("#15803D"))
            self.tree.setCurrentItem(node)
            node.setSelected(True)
            self._sync_drive_combo(self.selected_path)
        finally:
            self._updating_checks = prev

    def _on_item_expanded(self, item: QTreeWidgetItem) -> None:
        self._ensure_loaded(item)

    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._updating_checks or column != 0 or item.data(0, _ROLE_PLACEHOLDER):
            return
        state = item.checkState(0)
        if state == Qt.CheckState.Checked:
            self._set_selected_node(item)
            self.target_changed.emit(self.selected_path)
        elif state == Qt.CheckState.Unchecked:
            item_path = normalize_windows_path(str(item.data(0, _ROLE_FULL_PATH) or ""))
            if item_path.lower() == self.selected_path.lower():
                root = self.tree.topLevelItem(0)
                if root is not None:
                    self._set_selected_node(root)
                    self.target_changed.emit(self.selected_path)

    def _on_item_double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        if item.data(0, _ROLE_PLACEHOLDER):
            return
        self._set_selected_node(item)
        self.target_changed.emit(self.selected_path)

    def _go_up(self) -> None:
        parent = _parent_dir(self._browse_root)
        if not parent:
            return
        keep_selected = self.selected_path
        self._browse_root = parent
        self._reload_tree(select_path=keep_selected)

    def _find_node_by_path(self, target_path: str) -> QTreeWidgetItem | None:
        target_l = normalize_windows_path(target_path).lower()

        def _walk(node: QTreeWidgetItem) -> QTreeWidgetItem | None:
            if node.data(0, _ROLE_PLACEHOLDER):
                return None
            fp = str(node.data(0, _ROLE_FULL_PATH) or "").lower()
            if fp == target_l:
                return node
            if node.data(0, _ROLE_LOADED):
                for i in range(node.childCount()):
                    found = _walk(node.child(i))
                    if found is not None:
                        return found
            return None

        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            if top is not None:
                found = _walk(top)
                if found is not None:
                    return found
        return None

    def select_path(self, full_path: str) -> bool:
        """Select a directory node under the current browse root if present."""
        norm = normalize_windows_path(full_path)
        top = self.tree.topLevelItem(0)
        if top is None:
            return False
        target = self._expand_to_path(top, norm)
        if target is None:
            return False
        self.tree.blockSignals(True)
        try:
            self._set_selected_node(target)
        finally:
            self.tree.blockSignals(False)
        self.target_changed.emit(self.selected_path)
        return normalize_windows_path(str(target.data(0, _ROLE_FULL_PATH) or "")).lower() == norm.lower()

    def create_subfolder(self, name: str) -> str:
        """Create a subfolder inside the currently selected directory via SyncEndpoint."""
        err = _validate_new_folder_name(name)
        if err:
            raise ValueError(err)
        folder_name = name.strip()
        if not self.selected_path:
            raise ValueError("请先选择一个目标父目录。")

        ep_cfg = self._cfg.model_copy(
            update={
                "path": self.selected_path,
                "target_kind": "directory",
            }
        )
        ep = create_endpoint(ep_cfg)
        try:
            ep.ensure_dir(folder_name)
        finally:
            ep.close()

        new_full_path = _join_root(self.selected_path, folder_name)
        parent_node = self._find_node_by_path(self.selected_path)
        self.tree.blockSignals(True)
        try:
            if parent_node is not None:
                self._ensure_loaded(parent_node, force_reload=True)
                parent_node.setExpanded(True)
                new_node = self._find_node_by_path(new_full_path)
                if new_node is not None:
                    self._set_selected_node(new_node)
                else:
                    self.selected_path = new_full_path
                    self.target_path_edit.setText(new_full_path)
            else:
                self._reload_tree(select_path=new_full_path)
        finally:
            self.tree.blockSignals(False)
        self.target_changed.emit(self.selected_path)
        return self.selected_path

    def _prompt_new_folder(self) -> None:
        if not self.selected_path:
            QMessageBox.warning(self, "提示", "请先选择一个父目录。")
            return
        name, ok = QInputDialog.getText(
            self,
            "新建目标文件夹",
            f"将在以下目录中新建文件夹：\n{self.selected_path}\n\n请输入文件夹名称：",
        )
        if not ok:
            return
        try:
            self.create_subfolder(name)
        except Exception as exc:
            QMessageBox.warning(self, "新建文件夹失败", str(exc))

    def _apply_filter(self, text: str) -> None:
        keyword = text.strip().lower()

        def _filter_node(node: QTreeWidgetItem) -> bool:
            if node.data(0, _ROLE_PLACEHOLDER):
                return True
            matched = not keyword or keyword in node.text(0).lower()
            child_matched = False
            if node.data(0, _ROLE_LOADED):
                for i in range(node.childCount()):
                    if _filter_node(node.child(i)):
                        child_matched = True
            visible = matched or child_matched
            node.setHidden(not visible)
            return visible

        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            if top is not None:
                _filter_node(top)

    def get_target_kind(self) -> TargetKind:
        return "drive" if _is_drive_root(self.selected_path) else "directory"

    def close_endpoint(self) -> None:
        if self._ep is not None:
            self._ep.close()
            self._ep = None


def _make_placeholder_pane(title: str, message: str) -> QFrame:
    frame = QFrame()
    frame.setObjectName("Card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(20, 20, 20, 20)
    lbl_title = QLabel(title)
    lbl_title.setObjectName("BadgeSlate")
    lbl_msg = QLabel(message)
    lbl_msg.setWordWrap(True)
    lbl_msg.setStyleSheet("color: #64748B;")
    layout.addWidget(lbl_title, alignment=Qt.AlignmentFlag.AlignLeft)
    layout.addSpacing(12)
    layout.addWidget(lbl_msg)
    layout.addStretch()
    return frame


class SelectiveTreeDialog(QDialog):
    """Dual-pane dialog keeping Left and Right endpoints completely separate.

    - Left → Right (`backup_left_to_right`, `mirror_left`):
      Left pane checks source folders/files; Right pane selects/creates destination dir.
    - Right → Left (`backup_right_to_left`, `mirror_right`):
      Left pane selects/creates destination dir; Right pane checks source folders/files.
    - Bidirectional (`bidirectional_merge`):
      Both panes independently display their own checkable trees and cross-mirror toggles.
    """

    def __init__(
        self,
        left_cfg: EndpointConfig,
        right_cfg: EndpointConfig | None = None,
        initial_selected: list[str] | None = None,
        strategy: SyncStrategy = "backup_left_to_right",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._left_cfg = left_cfg
        self._right_cfg = right_cfg
        self._strategy: SyncStrategy = strategy
        self._initial_selected = normalize_selected_paths(initial_selected or [])
        self._mirroring = False

        self.selected_paths: list[str] = list(self._initial_selected)
        self.left_target_path: str = normalize_windows_path(left_cfg.path)
        self.left_target_kind: TargetKind = left_cfg.target_kind
        self.right_target_path: str = normalize_windows_path(right_cfg.path) if right_cfg else ""
        self.right_target_kind: TargetKind = right_cfg.target_kind if right_cfg else "directory"

        self.left_pane: QFrame
        self.right_pane: QFrame
        self.source_pane: _SourceCheckPane | None = None
        self.target_pane: _TargetDirPane | None = None

        self.setWindowTitle("勾选同步内容与目标目录（左右独立显示）")
        self.resize(1080, 680)
        self._build_ui()
        self._update_footer_summary()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # Header instruction card
        hdr = QFrame()
        hdr.setObjectName("Card")
        hdr_layout = QVBoxLayout(hdr)
        hdr_layout.setContentsMargins(14, 10, 14, 10)
        hdr_layout.setSpacing(4)
        if self._strategy in ("backup_left_to_right", "mirror_left"):
            title = "方向：左 → 右  |  左侧勾选要同步的内容，右侧选择同步进去的目标目录"
        elif self._strategy in ("backup_right_to_left", "mirror_right"):
            title = "方向：右 → 左  |  右侧勾选要同步的内容，左侧选择同步进去的目标目录"
        else:
            title = "方向：双向合并  |  左右两端各自独立展示，勾选需要同步的文件夹或文件"
        lbl_title = QLabel(title)
        lbl_title.setStyleSheet("font-weight: 700; color: #0F172A;")
        lbl_sub = QLabel(
            "两边目录完全分开显示，互不混杂；未勾选的内容不会被扫描、复制或镜像删除。"
        )
        lbl_sub.setObjectName("PageSubtitle")
        hdr_layout.addWidget(lbl_title)
        hdr_layout.addWidget(lbl_sub)
        layout.addWidget(hdr)

        # Dual-pane splitter
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)

        has_left = bool(self._left_cfg.path)
        has_right = self._right_cfg is not None and bool(self._right_cfg.path)
        left_target_ready = self._left_cfg.endpoint_type == "local" or (
            has_left and bool(self._left_cfg.peer_host) and bool(self._left_cfg.peer_token)
        )
        right_target_ready = self._right_cfg is not None and (
            self._right_cfg.endpoint_type == "local"
            or (
                has_right
                and bool(self._right_cfg.peer_host)
                and bool(self._right_cfg.peer_token)
            )
        )

        if self._strategy in ("backup_left_to_right", "mirror_left"):
            left_pane = _SourceCheckPane(
                "左侧 · 勾选同步内容", "BadgeBlue", self._left_cfg, self._initial_selected
            )
            right_pane: QFrame
            if right_target_ready and self._right_cfg is not None:
                src_anchor = (
                    PureWindowsPath(normalize_windows_path(self._left_cfg.path)).anchor
                    if self._left_cfg.path
                    else ""
                )
                right_pane = _TargetDirPane(
                    "右侧 · 选择目标目录",
                    "BadgeGreen",
                    self._right_cfg,
                    preferred_exclude_drive=src_anchor,
                )
                right_pane.target_changed.connect(self._on_target_changed)
                self.target_pane = right_pane
            else:
                right_pane = _make_placeholder_pane(
                    "右侧 · 选择目标目录",
                    "尚未配置右侧目标路径（或局域网设备未填完 IP/配对码）。\n"
                    "你可以先在左侧勾选要同步的内容，保存后回主表单补充右侧目标路径。",
                )
            left_pane.selection_changed.connect(self._update_footer_summary)
            self.left_pane = left_pane
            self.right_pane = right_pane
            self.source_pane = left_pane

        elif self._strategy in ("backup_right_to_left", "mirror_right"):
            left_pane_t: QFrame
            if left_target_ready:
                src_anchor = (
                    PureWindowsPath(normalize_windows_path(self._right_cfg.path)).anchor
                    if (self._right_cfg is not None and self._right_cfg.path)
                    else ""
                )
                left_pane_t = _TargetDirPane(
                    "左侧 · 选择目标目录",
                    "BadgeGreen",
                    self._left_cfg,
                    preferred_exclude_drive=src_anchor,
                )
                left_pane_t.target_changed.connect(self._on_target_changed)
                self.target_pane = left_pane_t
            else:
                left_pane_t = _make_placeholder_pane(
                    "左侧 · 选择目标目录",
                    "尚未配置左侧目标路径，请先填写左侧路径。",
                )
            if has_right and self._right_cfg is not None:
                right_pane_s = _SourceCheckPane(
                    "右侧 · 勾选同步内容", "BadgeBlue", self._right_cfg, self._initial_selected
                )
                right_pane_s.selection_changed.connect(self._update_footer_summary)
                self.source_pane = right_pane_s
                self.right_pane = right_pane_s
            else:
                self.right_pane = _make_placeholder_pane(
                    "右侧 · 勾选同步内容",
                    "尚未配置右侧源路径（或局域网设备未填完 IP/配对码）。",
                )
            self.left_pane = left_pane_t

        else:
            left_bi = _SourceCheckPane(
                "左侧 · 勾选同步内容", "BadgeBlue", self._left_cfg, self._initial_selected
            )
            left_bi.selection_changed.connect(self._update_footer_summary)
            self.left_pane = left_bi
            self.source_pane = left_bi
            if has_right and self._right_cfg is not None:
                right_bi = _SourceCheckPane(
                    "右侧 · 勾选同步内容", "BadgeBlue", self._right_cfg, self._initial_selected
                )
                right_bi.selection_changed.connect(self._update_footer_summary)
                left_bi.item_toggled.connect(
                    lambda rel, st: self._mirror_toggle(right_bi, rel, st)
                )
                right_bi.item_toggled.connect(
                    lambda rel, st: self._mirror_toggle(left_bi, rel, st)
                )
                self.right_pane = right_bi
            else:
                self.right_pane = _make_placeholder_pane(
                    "右侧 · 勾选同步内容",
                    "尚未配置右侧路径（或局域网设备未填完 IP/配对码）。",
                )

        # Backward-compatible aliases pointing at the primary source checkable tree
        if self.source_pane is not None:
            self.tree = self.source_pane.tree
            self.select_all_checkbox = self.source_pane.select_all_checkbox

        splitter.addWidget(self.left_pane)
        splitter.addWidget(self.right_pane)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, 1)

        # Footer preview & buttons
        btn_row = QHBoxLayout()
        self.status_hint = QLabel("")
        self.status_hint.setStyleSheet("color: #0F172A; font-weight: 500;")
        self.status_hint.setWordWrap(True)
        btn_row.addWidget(self.status_hint, 1)

        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton("确定保存设置")
        btn_ok.setObjectName("PrimaryButton")
        btn_ok.clicked.connect(self._on_confirm)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_ok)
        layout.addLayout(btn_row)

    def _mirror_toggle(self, other_pane: _SourceCheckPane, rel_path: str, state_val: int) -> None:
        if self._mirroring:
            return
        self._mirroring = True
        try:
            other_pane.set_path_checked(rel_path, Qt.CheckState(state_val))
        finally:
            self._mirroring = False

    def _on_target_changed(self, _path: str) -> None:
        self._update_footer_summary()

    def get_selected_paths(self) -> list[str]:
        if self._strategy in ("backup_left_to_right", "mirror_left"):
            return self.source_pane.get_selected_paths() if self.source_pane else []
        if self._strategy in ("backup_right_to_left", "mirror_right"):
            return self.source_pane.get_selected_paths() if self.source_pane else []
        # Bidirectional: combine both independent source panes
        combined: list[str] = []
        if isinstance(self.left_pane, _SourceCheckPane):
            combined.extend(self.left_pane.get_selected_paths())
        if isinstance(self.right_pane, _SourceCheckPane):
            combined.extend(self.right_pane.get_selected_paths())
        return normalize_selected_paths(combined)

    def _target_changed_from_initial(self) -> bool:
        if self.target_pane is None:
            return False
        if self._strategy in ("backup_left_to_right", "mirror_left"):
            orig = normalize_windows_path(self._right_cfg.path) if self._right_cfg else ""
        else:
            orig = normalize_windows_path(self._left_cfg.path)
        return self.target_pane.selected_path.lower() != orig.lower()

    def _update_footer_summary(self) -> None:
        count = len(self.get_selected_paths())
        if self._strategy in ("backup_left_to_right", "mirror_left"):
            if self.target_pane is not None:
                self.status_hint.setText(
                    f"已勾选 {count} 项  →  同步到右侧：{self.target_pane.selected_path}"
                )
            else:
                self.status_hint.setText(f"已勾选 {count} 项（右侧目标目录待填写）")
        elif self._strategy in ("backup_right_to_left", "mirror_right"):
            if self.target_pane is not None:
                self.status_hint.setText(
                    f"已勾选 {count} 项  →  同步到左侧：{self.target_pane.selected_path}"
                )
            else:
                self.status_hint.setText(f"已勾选 {count} 项（左侧目标目录待填写）")
        else:
            self.status_hint.setText(f"双向合并：共已勾选 {count} 项（左右各自独立展示）")

    def _on_confirm(self) -> None:
        selected = self.get_selected_paths()
        target_changed = self._target_changed_from_initial()

        if self._strategy in ("backup_left_to_right", "mirror_left"):
            source_is_drive = self._left_cfg.target_kind == "drive"
        elif self._strategy in ("backup_right_to_left", "mirror_right"):
            source_is_drive = bool(self._right_cfg and self._right_cfg.target_kind == "drive")
        else:
            source_is_drive = self._left_cfg.target_kind == "drive" or bool(
                self._right_cfg and self._right_cfg.target_kind == "drive"
            )

        if not selected:
            if target_changed and not source_is_drive:
                # Allow updating destination dir cleanly while keeping whole directory sync
                pass
            elif target_changed and source_is_drive:
                box = QMessageBox(self)
                box.setIcon(QMessageBox.Icon.Question)
                box.setWindowTitle("确认同步范围")
                box.setText(
                    "你已选择了新的目标目录，但源端是整块磁盘且尚未勾选要同步的子内容。\n"
                    "建议先勾选需要的文件夹或文件，避免同步整盘。"
                )
                btn_pick = box.addButton("去勾选源端内容（推荐）", QMessageBox.ButtonRole.AcceptRole)
                btn_all = box.addButton(
                    "确认同步整盘到此目标目录", QMessageBox.ButtonRole.DestructiveRole
                )
                box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
                box.exec()
                clicked = box.clickedButton()
                if clicked == btn_pick or clicked != btn_all:
                    return
            else:
                QMessageBox.information(
                    self,
                    "未勾选任何内容",
                    "当前未勾选任何项，目标目录也未改变。\n"
                    "如需同步全部内容，请取消后使用「清空勾选（同步全部）」；\n"
                    "否则请至少勾选 1 个需要同步的文件夹或文件，或在目标端选择新的目录。",
                )
                return

        self.selected_paths = selected
        if self.target_pane is not None:
            new_path = normalize_windows_path(self.target_pane.selected_path)
            new_kind = self.target_pane.get_target_kind()
            if self._strategy in ("backup_left_to_right", "mirror_left"):
                self.right_target_path = new_path
                self.right_target_kind = new_kind
            else:
                self.left_target_path = new_path
                self.left_target_kind = new_kind

        self.accept()

    def _close_endpoints(self) -> None:
        if isinstance(self.left_pane, (_SourceCheckPane, _TargetDirPane)):
            self.left_pane.close_endpoint()
        if isinstance(self.right_pane, (_SourceCheckPane, _TargetDirPane)):
            self.right_pane.close_endpoint()

    def closeEvent(self, event) -> None:
        self._close_endpoints()
        super().closeEvent(event)

    def done(self, result: int) -> None:
        self._close_endpoints()
        super().done(result)

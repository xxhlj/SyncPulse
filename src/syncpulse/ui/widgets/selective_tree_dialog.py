"""Lazy-loading checkable tree dialog for selective drive/directory sync."""

from __future__ import annotations

from pathlib import PureWindowsPath
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from syncpulse.core.endpoints import SyncEndpoint, create_endpoint
from syncpulse.core.models import (
    DEFAULT_DRIVE_IGNORES,
    EndpointConfig,
    normalize_selected_paths,
)
from syncpulse.core.scanner import ALWAYS_IGNORED_NAMES, matches_ignore
from syncpulse.ui.theme import format_bytes

_ROLE_REL_PATH = Qt.ItemDataRole.UserRole + 1
_ROLE_IS_DIR = Qt.ItemDataRole.UserRole + 2
_ROLE_LOADED = Qt.ItemDataRole.UserRole + 3
_ROLE_PLACEHOLDER = Qt.ItemDataRole.UserRole + 4


def _join_root(root_path: str, rel_path: str) -> str:
    if not rel_path:
        return root_path
    parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
    return str(PureWindowsPath(root_path).joinpath(*parts))


class SelectiveTreeDialog(QDialog):
    """Lets users check specific folders/files to sync inside a drive or directory."""

    def __init__(
        self,
        left_cfg: EndpointConfig,
        right_cfg: EndpointConfig | None = None,
        initial_selected: list[str] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._left_cfg = left_cfg
        self._right_cfg = right_cfg
        self._left_ep: SyncEndpoint | None = create_endpoint(left_cfg) if left_cfg.path else None
        self._right_ep: SyncEndpoint | None = (
            create_endpoint(right_cfg)
            if (right_cfg is not None and right_cfg.path and right_cfg.target_kind != "file")
            else None
        )
        self._initial_selected = normalize_selected_paths(initial_selected or [])
        self._initial_lower = [p.lower() for p in self._initial_selected]
        self._ignore_drive_root = (
            left_cfg.target_kind == "drive"
            or (right_cfg is not None and right_cfg.target_kind == "drive")
        )
        self._updating_checks = False
        self._warnings: list[str] = []
        self.selected_paths: list[str] = list(self._initial_selected)

        self.setWindowTitle("勾选要同步的内容（未勾选的不同步）")
        self.resize(840, 620)
        self._build_ui()
        self._load_root()
        self._expand_initial_ancestors()
        self._update_count_label()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # Header card
        hdr = QFrame()
        hdr.setObjectName("Card")
        hdr_layout = QVBoxLayout(hdr)
        hdr_layout.setContentsMargins(14, 10, 14, 10)
        hdr_layout.setSpacing(4)
        roots = f"左侧：{self._left_cfg.display_label()}"
        if self._right_cfg is not None and self._right_cfg.path:
            roots += f"\n右侧：{self._right_cfg.display_label()}"
        lbl_roots = QLabel(roots)
        lbl_roots.setStyleSheet("font-weight: 600; color: #0F172A;")
        lbl_roots.setWordWrap(True)
        lbl_hint = QLabel(
            "只勾选需要同步的文件夹或文件；未勾选的内容不会被扫描、不会被复制，也不会被镜像删除。"
        )
        lbl_hint.setObjectName("PageSubtitle")
        lbl_hint.setWordWrap(True)
        hdr_layout.addWidget(lbl_roots)
        hdr_layout.addWidget(lbl_hint)
        layout.addWidget(hdr)

        # Warning banner (hidden when no errors)
        self.warning_frame = QFrame()
        self.warning_frame.setObjectName("WarningBanner")
        wl = QHBoxLayout(self.warning_frame)
        wl.setContentsMargins(12, 6, 12, 6)
        self.warning_label = QLabel("")
        self.warning_label.setStyleSheet("color: #92400E;")
        self.warning_label.setWordWrap(True)
        wl.addWidget(self.warning_label)
        self.warning_frame.setVisible(False)
        layout.addWidget(self.warning_frame)

        # Toolbar
        tb = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("按名称筛选当前已加载项…")
        self.search_edit.textChanged.connect(self._apply_filter)

        btn_check_all = QPushButton("全选顶层")
        btn_check_all.clicked.connect(self._check_all_top_level)
        btn_uncheck_all = QPushButton("全部取消")
        btn_uncheck_all.clicked.connect(self._uncheck_all)

        self.count_badge = QLabel("已勾选 0 项")
        self.count_badge.setObjectName("BadgeBlue")

        tb.addWidget(self.search_edit, 1)
        tb.addWidget(btn_check_all)
        tb.addWidget(btn_uncheck_all)
        tb.addWidget(self.count_badge)
        layout.addLayout(tb)

        # Lazy-loaded checkable tree
        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["名称（勾选即同步）", "类型", "大小", "所在端"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        hdr_view = self.tree.header()
        hdr_view.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr_view.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr_view.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr_view.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemExpanded.connect(self._on_item_expanded)
        self.tree.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self.tree, 1)

        # Footer buttons
        btn_row = QHBoxLayout()
        self.status_hint = QLabel("提示：展开文件夹可按需继续勾选其下级子文件夹或单个文件。")
        self.status_hint.setObjectName("PageSubtitle")
        btn_row.addWidget(self.status_hint, 1)

        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton("确定保存勾选")
        btn_ok.setObjectName("PrimaryButton")
        btn_ok.clicked.connect(self._on_confirm)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_ok)
        layout.addLayout(btn_row)

    def _fetch_side_children(
        self,
        ep: SyncEndpoint | None,
        cfg: EndpointConfig | None,
        rel_dir: str,
        side_label: str,
    ) -> list[dict[str, Any]]:
        if ep is None or cfg is None or not cfg.path or cfg.target_kind == "file":
            return []
        target = _join_root(cfg.path, rel_dir)
        try:
            return ep.list_children(target)
        except FileNotFoundError:
            return []
        except Exception as exc:
            msg = f"[{side_label}] 无法读取 {target}: {exc}"
            if msg not in self._warnings:
                self._warnings.append(msg)
            return []

    def _fetch_merged_children(self, rel_dir: str) -> list[dict[str, Any]]:
        left_items = self._fetch_side_children(self._left_ep, self._left_cfg, rel_dir, "左侧")
        right_items = self._fetch_side_children(self._right_ep, self._right_cfg, rel_dir, "右侧")

        if self._warnings:
            shown = self._warnings[:2]
            extra = f"（另有 {len(self._warnings) - 2} 条）" if len(self._warnings) > 2 else ""
            self.warning_label.setText("；".join(shown) + extra)
            self.warning_frame.setVisible(True)

        ignore_pats = list(ALWAYS_IGNORED_NAMES)
        if self._ignore_drive_root and not rel_dir:
            ignore_pats = list(DEFAULT_DRIVE_IGNORES) + ignore_pats

        merged: dict[str, dict[str, Any]] = {}
        for item in left_items:
            name = str(item.get("name", ""))
            rel = f"{rel_dir}/{name}" if rel_dir else name
            if matches_ignore(rel, name, ignore_pats):
                continue
            merged[name.lower()] = {
                "name": name,
                "rel_path": rel,
                "is_dir": bool(item.get("is_dir")),
                "size": int(item.get("size", 0)),
                "has_left": True,
                "has_right": False,
            }

        for item in right_items:
            name = str(item.get("name", ""))
            rel = f"{rel_dir}/{name}" if rel_dir else name
            if matches_ignore(rel, name, ignore_pats):
                continue
            key = name.lower()
            if key in merged:
                merged[key]["has_right"] = True
                if not merged[key]["is_dir"] and int(item.get("size", 0)) > merged[key]["size"]:
                    merged[key]["size"] = int(item.get("size", 0))
            else:
                merged[key] = {
                    "name": name,
                    "rel_path": rel,
                    "is_dir": bool(item.get("is_dir")),
                    "size": int(item.get("size", 0)),
                    "has_left": False,
                    "has_right": True,
                }

        rows = list(merged.values())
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
        side = "双端都有" if (entry["has_left"] and entry["has_right"]) else (
            "仅左侧" if entry["has_left"] else "仅右侧"
        )
        type_text = "文件夹" if is_dir else "文件"
        size_text = "—" if is_dir else format_bytes(entry["size"])

        node = QTreeWidgetItem([entry["name"], type_text, size_text, side])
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
            for entry in self._fetch_merged_children(""):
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
            # Remove placeholder child
            while item.childCount() > 0:
                item.removeChild(item.child(0))
            children = self._fetch_merged_children(rel_dir)
            for entry in children:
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
        """Lazily expand ancestors of deep pre-selected paths so tri-state displays accurately."""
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
        self._update_count_label()

    def _check_all_top_level(self) -> None:
        self._updating_checks = True
        try:
            for i in range(self.tree.topLevelItemCount()):
                node = self.tree.topLevelItem(i)
                if node is None:
                    continue
                node.setCheckState(0, Qt.CheckState.Checked)
                if node.data(0, _ROLE_LOADED):
                    self._set_descendants_state(node, Qt.CheckState.Checked)
        finally:
            self._updating_checks = False
        self._update_count_label()

    def _uncheck_all(self) -> None:
        self._updating_checks = True
        try:
            for i in range(self.tree.topLevelItemCount()):
                node = self.tree.topLevelItem(i)
                if node is None:
                    continue
                node.setCheckState(0, Qt.CheckState.Unchecked)
                if node.data(0, _ROLE_LOADED):
                    self._set_descendants_state(node, Qt.CheckState.Unchecked)
        finally:
            self._updating_checks = False
        self._update_count_label()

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
                # Preserve initial selections inside unexpanded branch
                rel_l = rel_path.lower()
                for orig in self._initial_selected:
                    if orig.lower().startswith(f"{rel_l}/"):
                        out.append(orig)

    def get_selected_paths(self) -> list[str]:
        """Return compact normalized relative paths currently checked."""
        result: list[str] = []
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            if top is not None:
                self._collect_checked(top, result)
        return normalize_selected_paths(result)

    def _update_count_label(self) -> None:
        count = len(self.get_selected_paths())
        self.count_badge.setText(f"已勾选 {count} 项")
        self.count_badge.setObjectName("BadgeGreen" if count > 0 else "BadgeSlate")
        self.count_badge.style().unpolish(self.count_badge)
        self.count_badge.style().polish(self.count_badge)

    def _on_confirm(self) -> None:
        selected = self.get_selected_paths()
        if not selected:
            QMessageBox.information(
                self,
                "未勾选任何内容",
                "当前未勾选任何项。\n如需同步全部内容，请取消后使用「清空勾选（同步全部）」；\n"
                "否则请至少勾选 1 个需要同步的文件夹或文件。",
            )
            return
        self.selected_paths = selected
        self.accept()

    def _close_endpoints(self) -> None:
        if self._left_ep is not None:
            self._left_ep.close()
            self._left_ep = None
        if self._right_ep is not None:
            self._right_ep.close()
            self._right_ep = None

    def closeEvent(self, event) -> None:
        self._close_endpoints()
        super().closeEvent(event)

    def done(self, result: int) -> None:
        self._close_endpoints()
        super().done(result)

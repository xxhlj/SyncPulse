"""Offscreen PySide6 smoke tests for MainWindow, TaskEditorDialog, and DiffSyncDialog."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from syncpulse.core.diff_engine import compare_endpoints
from syncpulse.core.endpoints import LocalEndpoint
from syncpulse.core.executor import execute_diff_items
from syncpulse.core.models import EndpointConfig, SyncTask
from syncpulse.storage.config_store import ConfigStore
from syncpulse.storage.runtime_log import close_runtime_logging
from syncpulse.storage.task_store import TaskStore
from syncpulse.ui.dialogs.diff_sync_dialog import DiffSyncDialog
from syncpulse.ui.dialogs.task_editor import TaskEditorDialog
from syncpulse.ui.main_window import MainWindow
from syncpulse.ui.widgets.move_resolution_dialog import MoveResolutionDialog
from syncpulse.ui.widgets.selective_tree_dialog import (
    SelectiveTreeDialog,
    _compute_initial_browse_root,
)
from syncpulse.ui.widgets.sync_record_dialog import SyncRecordDetailDialog


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_main_window_and_dialogs_smoke(
    isolated_data_dir: Path, sample_pair: tuple[Path, Path]
) -> None:
    _get_app()
    left, right = sample_pair

    config_store = ConfigStore(isolated_data_dir)
    task_store = TaskStore(isolated_data_dir)
    task = SyncTask(
        name="冒烟测试任务",
        left=EndpointConfig(path=str(left)),
        right=EndpointConfig(path=str(right)),
        default_strategy="mirror_left",
    )
    task_store.upsert_task(task)

    win = MainWindow(
        config_store=config_store,
        task_store=task_store,
        start_services=False,
    )
    try:
        assert win.tasks_list_layout.count() >= 2  # task card + stretch
        win.switch_page(1)
        win.switch_page(2)
        win.switch_page(3)  # 运行日志
        assert "主窗口初始化完成" in win.runtime_log_view.toPlainText()
        win.log_level_filter.setCurrentIndex(win.log_level_filter.findData("ERROR"))
        win.log_level_filter.setCurrentIndex(win.log_level_filter.findData("ALL"))
        win.switch_page(4)  # 设置
        win.switch_page(0)

        editor = TaskEditorDialog(task=task, discovery=win.discovery, parent=win)
        try:
            assert editor.name_edit.text() == "冒烟测试任务"
            assert editor.left_picker.validate() is None
            assert editor.right_picker.validate() is None
        finally:
            editor.close()

        left_ep = LocalEndpoint(task.left)
        right_ep = LocalEndpoint(task.right)
        items, warnings = compare_endpoints(
            left_ep, right_ep, task.ignore_patterns, strategy="mirror_left"
        )

        diff_dlg = DiffSyncDialog(
            task=task,
            task_store=task_store,
            auto_scan=False,
            prompt_on_moves=False,
            parent=win,
        )
        try:
            diff_dlg.load_items_for_test(items, warnings)
            assert diff_dlg.table.rowCount() > 0

            # Switch preset to mirror_right and verify actions update
            diff_dlg._apply_global_strategy("mirror_right")
            assert any(i.action == "delete_left" for i in diff_dlg._items)

            # Switch preset to backup_left_to_right and verify zero deletes
            diff_dlg._apply_global_strategy("backup_left_to_right")
            assert any(i.action == "copy_left_to_right" for i in diff_dlg._items)
            assert not any(i.action in ("delete_left", "delete_right") for i in diff_dlg._items)

            # Switch preset to bidirectional_merge
            diff_dlg._apply_global_strategy("bidirectional_merge")
            assert any(i.action == "copy_left_to_right" for i in diff_dlg._items)
            assert any(i.action == "copy_right_to_left" for i in diff_dlg._items)
        finally:
            diff_dlg.close()

        # SelectiveTreeDialog tri-state checkbox & path collection smoke test
        sel_dlg = SelectiveTreeDialog(
            left_cfg=task.left,
            right_cfg=task.right,
            initial_selected=["docs/same.txt"],
            parent=win,
        )
        try:
            assert sel_dlg.tree.topLevelItemCount() >= 3
            docs_node = None
            for i in range(sel_dlg.tree.topLevelItemCount()):
                node = sel_dlg.tree.topLevelItem(i)
                if node is not None and node.text(0) == "docs":
                    docs_node = node
                    break
            assert docs_node is not None
            assert docs_node.checkState(0) == Qt.CheckState.PartiallyChecked
            assert sel_dlg.get_selected_paths() == ["docs/same.txt"]

            # Checking parent folder collapses selection to ["docs"]
            docs_node.setCheckState(0, Qt.CheckState.Checked)
            assert sel_dlg.get_selected_paths() == ["docs"]
        finally:
            sel_dlg.close()

        # Execute real sync & record history, then reopen MainWindow to verify restart persistence
        sync_res = execute_diff_items(task, left_ep, right_ep, items)
        task_store.record_sync_result(task, sync_res, trigger="manual")
    finally:
        win.close()

    # Simulated app restart: brand-new TaskStore & MainWindow on same data dir
    win2 = MainWindow(
        config_store=ConfigStore(isolated_data_dir),
        task_store=TaskStore(isolated_data_dir),
        start_services=False,
    )
    try:
        win2.switch_page(2)  # 同步记录
        assert win2.logs_table.rowCount() == 1
        assert len(win2._filtered_history) == 1
        rec = win2._filtered_history[0]
        assert len(rec.operations) > 0

        detail_dlg = SyncRecordDetailDialog(rec, parent=win2)
        try:
            assert detail_dlg.ops_table.rowCount() == len(rec.operations)
        finally:
            detail_dlg.close()
    finally:
        win2.close()
        close_runtime_logging()


def test_move_resolution_dialog_smoke(tmp_path: Path) -> None:
    _get_app()
    left = tmp_path / "ML"
    right = tmp_path / "MR"
    (left / "new").mkdir(parents=True)
    (right / "old").mkdir(parents=True)
    data = b"moved identical bytes" * 20
    (left / "new" / "file.bin").write_bytes(data)
    (right / "old" / "file.bin").write_bytes(data)

    left_ep = LocalEndpoint(EndpointConfig(path=str(left)))
    right_ep = LocalEndpoint(EndpointConfig(path=str(right)))
    items, _ = compare_endpoints(
        left_ep, right_ep, [], strategy="bidirectional_merge", baseline_paths={"old/file.bin"}
    )
    moved_items = [i for i in items if i.status == "moved"]
    assert len(moved_items) == 1

    dlg = MoveResolutionDialog(
        moved_items=moved_items,
        left_label=left_ep.config.display_label(),
        right_label=right_ep.config.display_label(),
    )
    try:
        assert dlg.table.rowCount() == 1
        dlg._apply_all("move_left_to_right_path")
        assert dlg.chosen_actions[moved_items[0].rel_path] == "move_left_to_right_path"
        dlg._apply_all("move_right_to_left_path")
        assert dlg.chosen_actions[moved_items[0].rel_path] == "move_right_to_left_path"
    finally:
        dlg.close()


def test_selective_tree_dual_pane_and_select_all(tmp_path: Path) -> None:
    _get_app()
    left = tmp_path / "SRC_DISK"
    right = tmp_path / "DST_DISK"
    (left / "L_only_dir").mkdir(parents=True)
    (left / "L_only_dir" / "a.txt").write_text("hello", encoding="utf-8")
    (left / "L_file.txt").write_text("world", encoding="utf-8")

    (right / "R_target" / "sub").mkdir(parents=True)
    (right / "R_other").mkdir(parents=True)
    (right / "R_ignored_file.txt").write_text("ignore me in dir picker", encoding="utf-8")

    left_cfg = EndpointConfig(path=str(left), target_kind="directory")
    right_cfg = EndpointConfig(path=str(right), target_kind="directory")

    # 1. Left -> Right: Left checks source content; Right picks/creates destination dir
    dlg = SelectiveTreeDialog(
        left_cfg=left_cfg,
        right_cfg=right_cfg,
        initial_selected=[],
        strategy="backup_left_to_right",
    )
    try:
        left_names = [
            dlg.left_pane.tree.topLevelItem(i).text(0)
            for i in range(dlg.left_pane.tree.topLevelItemCount())
        ]
        assert sorted(left_names) == ["L_file.txt", "L_only_dir"]
        assert "R_target" not in left_names
        assert "R_other" not in left_names

        right_root = dlg.right_pane.tree.topLevelItem(0)
        assert right_root is not None
        right_dir_names = [
            right_root.child(i).text(0) for i in range(right_root.childCount())
        ]
        assert sorted(right_dir_names) == ["R_other", "R_target"]
        assert "L_only_dir" not in right_dir_names
        assert "R_ignored_file.txt" not in right_dir_names

        # Click framed tri-state Select-All checkbox -> Checked (all selected)
        sa = dlg.select_all_checkbox
        assert sa.checkState() == Qt.CheckState.Unchecked
        sa.click()
        assert sa.checkState() == Qt.CheckState.Checked
        assert sorted(dlg.get_selected_paths()) == ["L_file.txt", "L_only_dir"]

        # Uncheck one item -> Select-All becomes PartiallyChecked
        first_node = dlg.left_pane.tree.topLevelItem(0)
        assert first_node is not None
        first_node.setCheckState(0, Qt.CheckState.Unchecked)
        assert sa.checkState() == Qt.CheckState.PartiallyChecked

        # Click Select-All from PartiallyChecked -> Checked again
        sa.click()
        assert sa.checkState() == Qt.CheckState.Checked
        assert sorted(dlg.get_selected_paths()) == ["L_file.txt", "L_only_dir"]

        # Click Select-All from Checked -> Unchecked (none selected)
        sa.click()
        assert sa.checkState() == Qt.CheckState.Unchecked
        assert dlg.get_selected_paths() == []

        # Re-select all for confirm check, pick R_target, and verify single-choice checkboxes
        sa.click()
        r_target_path = str(right / "R_target")
        assert dlg.target_pane is not None
        assert dlg.target_pane.drive_combo.count() >= 1
        assert _compute_initial_browse_root("D:\\PDF、word转换器") == "D:\\"
        assert _compute_initial_browse_root("C:\\a\\b\\c\\d") == "C:\\a\\b\\c\\d"

        assert dlg.target_pane.select_path(r_target_path)
        assert dlg.target_pane.selected_path == r_target_path

        # Verify single-choice checkable nodes & fallback to root on uncheck
        r_root = dlg.target_pane.tree.topLevelItem(0)
        assert r_root is not None
        assert bool(r_root.flags() & Qt.ItemFlag.ItemIsUserCheckable)
        assert r_root.checkState(0) == Qt.CheckState.Unchecked
        r_other_node = None
        r_target_node = None
        for i in range(r_root.childCount()):
            child = r_root.child(i)
            if child.text(0) == "R_other":
                r_other_node = child
            elif child.text(0) == "R_target":
                r_target_node = child
        assert r_target_node is not None and r_other_node is not None
        assert r_target_node.checkState(0) == Qt.CheckState.Checked
        r_other_node.setCheckState(0, Qt.CheckState.Checked)
        assert dlg.target_pane.selected_path == str(right / "R_other")
        assert r_target_node.checkState(0) == Qt.CheckState.Unchecked
        r_other_node.setCheckState(0, Qt.CheckState.Unchecked)
        assert dlg.target_pane.selected_path == str(right)
        assert r_root.checkState(0) == Qt.CheckState.Checked

        # Re-select R_target and create subfolder via SyncEndpoint
        assert dlg.target_pane.select_path(r_target_path)
        created_path = dlg.target_pane.create_subfolder("新备份目录")
        assert created_path == str(right / "R_target" / "新备份目录")
        assert (right / "R_target" / "新备份目录").is_dir()

        dlg._on_confirm()
        assert dlg.right_target_path == str(right / "R_target" / "新备份目录")
        assert dlg.right_target_kind == "directory"
        assert sorted(dlg.selected_paths) == ["L_file.txt", "L_only_dir"]
    finally:
        dlg.close()

    # 1b. Empty local right_cfg still opens a live target_pane with available drives
    dlg_empty_r = SelectiveTreeDialog(
        left_cfg=left_cfg,
        right_cfg=EndpointConfig(endpoint_type="local", path=""),
        initial_selected=[],
        strategy="backup_left_to_right",
    )
    try:
        assert dlg_empty_r.target_pane is not None
        assert dlg_empty_r.target_pane.drive_combo.count() >= 1
        assert bool(dlg_empty_r.target_pane.selected_path)
    finally:
        dlg_empty_r.close()

    # 2. Right -> Left: roles swap cleanly
    dlg_rl = SelectiveTreeDialog(
        left_cfg=left_cfg,
        right_cfg=right_cfg,
        initial_selected=[],
        strategy="backup_right_to_left",
    )
    try:
        assert dlg_rl.source_pane is dlg_rl.right_pane
        assert dlg_rl.target_pane is dlg_rl.left_pane
        dlg_rl.select_all_checkbox.click()
        assert sorted(dlg_rl.get_selected_paths()) == [
            "R_ignored_file.txt",
            "R_other",
            "R_target",
        ]
        assert dlg_rl.target_pane is not None
        assert dlg_rl.target_pane.select_path(str(left / "L_only_dir"))
        dlg_rl._on_confirm()
        assert dlg_rl.left_target_path == str(left / "L_only_dir")
        assert dlg_rl.left_target_kind == "directory"
    finally:
        dlg_rl.close()

    # 3. Bidirectional: both panes display independently with their own Select-All checkboxes
    dlg_bi = SelectiveTreeDialog(
        left_cfg=left_cfg,
        right_cfg=right_cfg,
        initial_selected=[],
        strategy="bidirectional_merge",
    )
    try:
        assert dlg_bi.target_pane is None
        bi_left = [
            dlg_bi.left_pane.tree.topLevelItem(i).text(0)
            for i in range(dlg_bi.left_pane.tree.topLevelItemCount())
        ]
        bi_right = [
            dlg_bi.right_pane.tree.topLevelItem(i).text(0)
            for i in range(dlg_bi.right_pane.tree.topLevelItemCount())
        ]
        assert sorted(bi_left) == ["L_file.txt", "L_only_dir"]
        assert sorted(bi_right) == ["R_ignored_file.txt", "R_other", "R_target"]

        dlg_bi.left_pane.tree.topLevelItem(0).setCheckState(0, Qt.CheckState.Checked)
        dlg_bi.right_pane.tree.topLevelItem(0).setCheckState(0, Qt.CheckState.Checked)
        combined = dlg_bi.get_selected_paths()
        assert dlg_bi.left_pane.tree.topLevelItem(0).text(0) in combined
        assert dlg_bi.right_pane.tree.topLevelItem(0).text(0) in combined
    finally:
        dlg_bi.close()


def test_non_modal_sync_window_and_fast_direct_mirror(
    isolated_data_dir: Path, tmp_path: Path
) -> None:
    app = _get_app()
    left = tmp_path / "FM_LEFT"
    right = tmp_path / "FM_RIGHT"
    left.mkdir()
    right.mkdir()

    (left / "same.txt").write_text("identical", encoding="utf-8")
    (right / "same.txt").write_text("identical", encoding="utf-8")
    os.utime(left / "same.txt", (1_700_000_000, 1_700_000_000))
    os.utime(right / "same.txt", (1_700_000_000, 1_700_000_000))

    (left / "new_left.txt").write_text("brand new", encoding="utf-8")
    (left / "updated.txt").write_text("newer content v2", encoding="utf-8")
    (right / "updated.txt").write_text("old", encoding="utf-8")
    os.utime(left / "updated.txt", (1_700_010_000, 1_700_010_000))
    os.utime(right / "updated.txt", (1_700_001_000, 1_700_001_000))
    (right / "extra_right.txt").write_text("delete me", encoding="utf-8")

    task = SyncTask(
        name="极速镜像测试",
        left=EndpointConfig(path=str(left), target_kind="directory"),
        right=EndpointConfig(path=str(right), target_kind="directory"),
        default_strategy="mirror_left",
        delete_policy="backup",
    )
    config_store = ConfigStore(isolated_data_dir)
    task_store = TaskStore(isolated_data_dir)
    task_store.upsert_task(task)

    win = MainWindow(config_store=config_store, task_store=task_store, start_services=False)
    try:
        dlg = win.open_diff_sync_dialog(task.id, confirm_fast_mirror=False)
        assert dlg is not None
        assert dlg.parent() is None
        assert not dlg.isModal()
        assert dlg.windowModality() == Qt.WindowModality.NonModal
        flags = dlg.windowFlags()
        assert bool(flags & Qt.WindowType.WindowMinimizeButtonHint)
        assert bool(flags & Qt.WindowType.WindowMaximizeButtonHint)
        assert not bool(flags & Qt.WindowType.WindowStaysOnTopHint)
        assert task.id in win._open_sync_dialogs

        # MainWindow stays completely unblocked while fast mirror runs
        win.switch_page(2)
        win.switch_page(0)
        editor = TaskEditorDialog(task=None, discovery=win.discovery, parent=win)
        editor.close()

        assert dlg._fast_worker is not None
        assert dlg._fast_worker.wait(5000)
        for _ in range(10):
            app.processEvents()

        assert not dlg.is_busy()
        assert not dlg.result_banner.isHidden()
        assert dlg._view_mode == "result"
        assert not dlg.result_filter_bar.isHidden()
        assert dlg.table.rowCount() >= 3

        # Filter post-sync detail table by deleted vs copied
        dlg.result_filter_combo.setCurrentIndex(dlg.result_filter_combo.findData("deleted"))
        deleted_paths = [dlg.table.item(r, 0).text() for r in range(dlg.table.rowCount())]
        assert any("extra_right.txt" in p for p in deleted_paths)
        dlg.result_filter_combo.setCurrentIndex(dlg.result_filter_combo.findData("copied"))
        copied_paths = [dlg.table.item(r, 0).text() for r in range(dlg.table.rowCount())]
        assert any("new_left.txt" in p for p in copied_paths)
        assert any("updated.txt" in p for p in copied_paths)

        assert (right / "new_left.txt").read_text(encoding="utf-8") == "brand new"
        assert (right / "updated.txt").read_text(encoding="utf-8") == "newer content v2"
        assert not (right / "extra_right.txt").exists()
        assert (right / ".syncpulse_backup").is_dir()

        history = task_store.list_history(task_id=task.id)
        assert len(history) == 1
        assert history[0].success

        dlg.close()
        app.processEvents()
        assert task.id not in win._open_sync_dialogs
    finally:
        win.close()
        close_runtime_logging()

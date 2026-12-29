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
from syncpulse.storage.task_store import TaskStore
from syncpulse.ui.dialogs.diff_sync_dialog import DiffSyncDialog
from syncpulse.ui.dialogs.task_editor import TaskEditorDialog
from syncpulse.ui.main_window import MainWindow
from syncpulse.ui.widgets.move_resolution_dialog import MoveResolutionDialog
from syncpulse.ui.widgets.selective_tree_dialog import SelectiveTreeDialog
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
        win.switch_page(3)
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

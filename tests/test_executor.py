"""End-to-end execution tests for local sync, safe deletion, single-file sync, and cancel."""

from __future__ import annotations

import threading
from pathlib import Path
from unittest.mock import patch

from syncpulse.core.diff_engine import compare_endpoints, should_scan_destination_full
from syncpulse.core.endpoints import LocalEndpoint, delete_local_entry, move_local_entry
from syncpulse.core.executor import execute_diff_items
from syncpulse.core.models import EndpointConfig, SyncTask


def test_mirror_left_backup_and_zero_diff(sample_pair: tuple[Path, Path]) -> None:
    left, right = sample_pair
    task = SyncTask(
        name="Mirror Left Test",
        left=EndpointConfig(path=str(left)),
        right=EndpointConfig(path=str(right)),
        default_strategy="mirror_left",
        delete_policy="backup",
    )
    left_ep = LocalEndpoint(task.left)
    right_ep = LocalEndpoint(task.right)

    items, _ = compare_endpoints(left_ep, right_ep, task.ignore_patterns, strategy="mirror_left")
    result = execute_diff_items(task, left_ep, right_ep, items)
    assert result.success is True
    assert result.errors == []
    assert (right / "仅左侧文件.txt").exists()
    assert not (right / "仅右侧文件.txt").exists()
    assert (right / "empty_left").is_dir()
    assert not (right / "empty_right").exists()
    assert (right / ".syncpulse_backup").is_dir()

    # Re-scan must show zero differences
    after_items, _ = compare_endpoints(left_ep, right_ep, task.ignore_patterns, strategy="mirror_left")
    assert all(item.status == "identical" for item in after_items)


def test_bidirectional_merge_zero_diff(sample_pair: tuple[Path, Path]) -> None:
    left, right = sample_pair
    task = SyncTask(
        name="Merge Test",
        left=EndpointConfig(path=str(left)),
        right=EndpointConfig(path=str(right)),
        default_strategy="bidirectional_merge",
        delete_policy="permanent",
    )
    left_ep = LocalEndpoint(task.left)
    right_ep = LocalEndpoint(task.right)

    items, _ = compare_endpoints(
        left_ep, right_ep, task.ignore_patterns, strategy="bidirectional_merge"
    )
    result = execute_diff_items(task, left_ep, right_ep, items)
    assert result.success is True
    assert (right / "仅左侧文件.txt").exists()
    assert (left / "仅右侧文件.txt").exists()
    assert (right / "docs" / "newer_left.txt").read_text(encoding="utf-8") == "new left version"
    assert (left / "docs" / "newer_right.txt").read_text(encoding="utf-8") == "new right version"

    after_items, _ = compare_endpoints(left_ep, right_ep, task.ignore_patterns)
    assert all(item.status == "identical" for item in after_items)


def test_single_file_sync_end_to_end(tmp_path: Path) -> None:
    src = tmp_path / "文档A.txt"
    dst = tmp_path / "文档A_副本.txt"
    src.write_text("单文件同步内容", encoding="utf-8")

    task = SyncTask(
        name="Single File",
        left=EndpointConfig(target_kind="file", path=str(src)),
        right=EndpointConfig(target_kind="file", path=str(dst)),
    )
    left_ep = LocalEndpoint(task.left)
    right_ep = LocalEndpoint(task.right)

    items, _ = compare_endpoints(left_ep, right_ep, [])
    result = execute_diff_items(task, left_ep, right_ep, items)
    assert result.success is True
    assert dst.read_text(encoding="utf-8") == "单文件同步内容"

    after_items, _ = compare_endpoints(left_ep, right_ep, [])
    assert len(after_items) == 1 and after_items[0].status == "identical"


def test_trash_fallback_to_backup_on_error(tmp_path: Path) -> None:
    target = tmp_path / "sample.txt"
    target.write_text("important", encoding="utf-8")

    with patch("syncpulse.core.endpoints.send2trash", side_effect=OSError("no recycle bin")):
        note = delete_local_entry(str(tmp_path), "directory", "sample.txt", False, "trash")

    assert not target.exists()
    assert note is not None and "已回退备份" in note
    backups = list((tmp_path / ".syncpulse_backup").rglob("sample.txt"))
    assert len(backups) == 1


def test_cancel_stops_execution(tmp_path: Path) -> None:
    left = tmp_path / "L"
    right = tmp_path / "R"
    left.mkdir()
    right.mkdir()
    (left / "a.bin").write_bytes(b"x" * 2048)

    task = SyncTask(
        name="Cancel Test",
        left=EndpointConfig(path=str(left)),
        right=EndpointConfig(path=str(right)),
    )
    left_ep = LocalEndpoint(task.left)
    right_ep = LocalEndpoint(task.right)
    items, _ = compare_endpoints(left_ep, right_ep, [])

    cancel_event = threading.Event()
    cancel_event.set()
    result = execute_diff_items(task, left_ep, right_ep, items, cancel_event=cancel_event)
    assert result.cancelled is True
    assert result.success is False
    assert not (right / "a.bin").exists()


def test_selective_drive_sync_leaves_unchecked_untouched(tmp_path: Path) -> None:
    left = tmp_path / "DriveL"
    right = tmp_path / "DriveR"
    (left / "勾选目录A").mkdir(parents=True)
    (left / "未勾选目录B").mkdir(parents=True)
    (right / "仅右侧未勾选目录C").mkdir(parents=True)

    (left / "勾选目录A" / "doc.txt").write_text("sync me", encoding="utf-8")
    (left / "未勾选目录B" / "secret.txt").write_text("do not copy", encoding="utf-8")
    (left / "勾选文件.txt").write_text("root checked", encoding="utf-8")
    (left / "未勾选文件.txt").write_text("root skipped", encoding="utf-8")
    (right / "仅右侧未勾选目录C" / "stay.txt").write_text("do not delete", encoding="utf-8")

    task = SyncTask(
        name="Selective Drive",
        left=EndpointConfig(target_kind="drive", path=str(left)),
        right=EndpointConfig(target_kind="drive", path=str(right)),
        default_strategy="mirror_left",
        delete_policy="permanent",
        selected_paths=["勾选目录A", "勾选文件.txt"],
    )
    left_ep = LocalEndpoint(task.left)
    right_ep = LocalEndpoint(task.right)

    items, _ = compare_endpoints(
        left_ep,
        right_ep,
        task.ignore_patterns,
        strategy="mirror_left",
        selected_paths=task.selected_paths,
    )
    res = execute_diff_items(task, left_ep, right_ep, items)
    assert res.success is True
    assert res.deleted_right == 0

    assert (right / "勾选目录A" / "doc.txt").read_text(encoding="utf-8") == "sync me"
    assert (right / "勾选文件.txt").read_text(encoding="utf-8") == "root checked"
    assert not (right / "未勾选目录B").exists()
    assert not (right / "未勾选文件.txt").exists()
    assert (right / "仅右侧未勾选目录C" / "stay.txt").read_text(encoding="utf-8") == "do not delete"
    assert len(res.operations) >= 3
    op_names = {op.display_name for op in res.operations}
    assert "勾选目录A/doc.txt" in op_names
    assert "勾选文件.txt" in op_names
    assert all(op.success for op in res.operations)


def test_inplace_move_zero_retransfer_collision_and_case_rename(tmp_path: Path) -> None:
    import os

    import pytest

    left = tmp_path / "L"
    right = tmp_path / "R"
    (left / "归档").mkdir(parents=True)
    (right / "原始").mkdir(parents=True)

    data = b"big moved content " * 200
    f_l = left / "归档" / "合同.docx"
    f_r = right / "原始" / "合同.docx"
    f_l.write_bytes(data)
    f_r.write_bytes(data)
    fixed_mtime = 1_700_200_000.0
    os.utime(f_l, (fixed_mtime, fixed_mtime))
    os.utime(f_r, (fixed_mtime, fixed_mtime))

    task = SyncTask(
        name="Move Test",
        left=EndpointConfig(path=str(left)),
        right=EndpointConfig(path=str(right)),
        default_strategy="mirror_left",
    )
    left_ep = LocalEndpoint(task.left)
    right_ep = LocalEndpoint(task.right)

    items, _ = compare_endpoints(left_ep, right_ep, [], strategy="mirror_left")
    moved = [i for i in items if i.status == "moved"]
    assert len(moved) == 1
    assert moved[0].action == "move_right_to_left_path"

    res = execute_diff_items(task, left_ep, right_ep, items)
    assert res.success is True
    assert res.moved_right == 1
    assert res.bytes_transferred == 0
    assert (right / "归档" / "合同.docx").read_bytes() == data
    assert not (right / "原始" / "合同.docx").exists()

    # Re-scan yields identical file
    after_items, _ = compare_endpoints(left_ep, right_ep, [], strategy="mirror_left")
    assert all(i.status == "identical" for i in after_items if not i.is_dir)

    # Collision check: NEVER overwrite a distinct existing file
    (right / "归档" / "其他.txt").write_text("existing distinct", encoding="utf-8")
    with pytest.raises(FileExistsError):
        move_local_entry(str(right), "directory", "归档/合同.docx", "归档/其他.txt")

    # Windows case-only rename works safely
    (right / "CaseName.txt").write_text("case test", encoding="utf-8")
    move_local_entry(str(right), "directory", "CaseName.txt", "casename.txt")
    assert (right / "casename.txt").read_text(encoding="utf-8") == "case test"


def test_concurrent_copy_pool_exact_results(tmp_path: Path) -> None:
    left = tmp_path / "CL"
    right = tmp_path / "CR"
    left.mkdir()
    right.mkdir()

    for i in range(40):
        (left / f"l_{i:02d}.bin").write_bytes(f"left-{i}".encode())
    for i in range(20):
        (right / f"r_{i:02d}.bin").write_bytes(f"right-{i}".encode())

    task = SyncTask(
        name="Concurrent Pool",
        left=EndpointConfig(path=str(left)),
        right=EndpointConfig(path=str(right)),
        default_strategy="bidirectional_merge",
    )
    left_ep = LocalEndpoint(task.left)
    right_ep = LocalEndpoint(task.right)
    items, _ = compare_endpoints(left_ep, right_ep, [], strategy="bidirectional_merge")

    res = execute_diff_items(task, left_ep, right_ep, items, max_workers=6)
    assert res.success is True
    assert res.errors == []
    assert res.copied_left_to_right == 40
    assert res.copied_right_to_left == 20
    assert len(res.operations) == 60
    assert all(op.success for op in res.operations)

    after_items, _ = compare_endpoints(left_ep, right_ep, [], strategy="bidirectional_merge")
    assert all(i.status == "identical" for i in after_items)


def test_backup_only_execution_preserves_destination_extras(sample_pair: tuple[Path, Path]) -> None:
    left, right = sample_pair
    task_lr = SyncTask(
        name="Backup Only L->R",
        left=EndpointConfig(path=str(left)),
        right=EndpointConfig(path=str(right)),
        default_strategy="backup_left_to_right",
        delete_policy="permanent",
    )
    left_ep = LocalEndpoint(task_lr.left)
    right_ep = LocalEndpoint(task_lr.right)

    items_lr, _ = compare_endpoints(
        left_ep, right_ep, task_lr.ignore_patterns, strategy="backup_left_to_right"
    )
    res_lr = execute_diff_items(task_lr, left_ep, right_ep, items_lr)
    assert res_lr.success is True
    assert res_lr.deleted_right == 0
    assert res_lr.deleted_left == 0
    assert (right / "仅左侧文件.txt").exists()
    assert (right / "docs" / "newer_left.txt").read_text(encoding="utf-8") == "new left version"
    # Destination-only file & folder must remain completely untouched
    assert (right / "仅右侧文件.txt").read_text(encoding="utf-8") == "right only data"
    assert (right / "empty_right").is_dir()

    # Now backup_right_to_left copies 仅右侧文件.txt back to left without deleting anything
    items_rl, _ = compare_endpoints(
        left_ep, right_ep, task_lr.ignore_patterns, strategy="backup_right_to_left"
    )
    res_rl = execute_diff_items(task_lr, left_ep, right_ep, items_rl)
    assert res_rl.success is True
    assert res_rl.deleted_left == 0
    assert res_rl.deleted_right == 0
    assert (left / "仅右侧文件.txt").read_text(encoding="utf-8") == "right only data"


def test_mirror_drive_selected_into_directory_cleans_leftovers_and_readonly(
    tmp_path: Path,
) -> None:
    import os
    import stat

    from syncpulse.core.diff_engine import override_item_action

    left = tmp_path / "DriveE"
    right = tmp_path / "TargetFolder"
    (left / "保留目录").mkdir(parents=True)
    (left / "不选目录").mkdir(parents=True)
    (left / "保留目录" / "new.txt").write_text("fresh data", encoding="utf-8")
    (left / "不选目录" / "skip.txt").write_text("should not sync", encoding="utf-8")

    # Right dedicated target folder contains old leftover dirs/files (including read-only)
    (right / "保留目录").mkdir(parents=True)
    (right / "保留目录" / "old_inside.txt").write_text("remove me", encoding="utf-8")
    (right / "以前存留目录" / "深层子目录").mkdir(parents=True)
    ro_file = right / "以前存留目录" / "深层子目录" / "readonly.txt"
    ro_file.write_text("locked readonly", encoding="utf-8")
    os.chmod(ro_file, stat.S_IREAD)
    (right / "旧散落文件.txt").write_text("old root file", encoding="utf-8")

    left_cfg = EndpointConfig(target_kind="drive", path=str(left))
    right_cfg = EndpointConfig(target_kind="directory", path=str(right))
    drive_right_cfg = EndpointConfig(target_kind="drive", path=str(right))

    # Drive -> Directory mirror cleans leftovers; Drive -> Drive keeps unchecked root items safe
    assert should_scan_destination_full(left_cfg, right_cfg, "mirror_left", ["保留目录"]) is True
    assert (
        should_scan_destination_full(left_cfg, drive_right_cfg, "mirror_left", ["保留目录"])
        is False
    )
    assert (
        should_scan_destination_full(left_cfg, right_cfg, "backup_left_to_right", ["保留目录"])
        is False
    )

    task = SyncTask(
        name="Drive Selected -> Dedicated Dir Mirror",
        left=left_cfg,
        right=right_cfg,
        default_strategy="mirror_left",
        delete_policy="permanent",
        selected_paths=["保留目录"],
    )
    left_ep = LocalEndpoint(task.left)
    right_ep = LocalEndpoint(task.right)

    items, _ = compare_endpoints(
        left_ep,
        right_ep,
        task.ignore_patterns,
        strategy="mirror_left",
        selected_paths=task.selected_paths,
        scan_destination_full=True,
    )
    res = execute_diff_items(task, left_ep, right_ep, items)
    assert res.success is True
    assert res.errors == []
    assert (right / "保留目录" / "new.txt").read_text(encoding="utf-8") == "fresh data"
    assert not (right / "保留目录" / "old_inside.txt").exists()
    assert not (right / "以前存留目录").exists()
    assert not (right / "旧散落文件.txt").exists()
    assert not (right / "不选目录").exists()

    # Partial-subtree safety: overriding one child to skip prevents whole-dir collapse delete
    (right / "保留目录" / "partial_dir").mkdir()
    (right / "保留目录" / "partial_dir" / "keep.txt").write_text("keep", encoding="utf-8")
    (right / "保留目录" / "partial_dir" / "drop.txt").write_text("drop", encoding="utf-8")
    items2, _ = compare_endpoints(
        left_ep,
        right_ep,
        task.ignore_patterns,
        strategy="mirror_left",
        selected_paths=task.selected_paths,
        scan_destination_full=True,
    )
    override_item_action(items2, "保留目录/partial_dir/keep.txt", "skip")
    override_item_action(items2, "保留目录/partial_dir", "skip")
    res2 = execute_diff_items(task, left_ep, right_ep, items2)
    assert res2.success is True
    assert (right / "保留目录" / "partial_dir" / "keep.txt").exists()
    assert not (right / "保留目录" / "partial_dir" / "drop.txt").exists()

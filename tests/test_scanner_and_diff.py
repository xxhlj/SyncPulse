"""Tests for scanner, ignore rules, diff comparison modes, strategies, and overrides."""

from __future__ import annotations

import os
from pathlib import Path

from syncpulse.core.diff_engine import (
    compare_endpoints,
    override_folder_strategy,
    override_item_action,
    summarize_plan,
)
from syncpulse.core.endpoints import LocalEndpoint
from syncpulse.core.models import SINGLE_FILE_KEY, EndpointConfig, normalize_selected_paths
from syncpulse.core.scanner import scan_local_path


def test_drive_ignores_and_custom_ignores(tmp_path: Path) -> None:
    (tmp_path / "$RECYCLE.BIN").mkdir()
    (tmp_path / "$RECYCLE.BIN" / "trash.bin").write_text("x", encoding="utf-8")
    (tmp_path / "System Volume Information").mkdir()
    (tmp_path / ".syncpulse_backup").mkdir()
    (tmp_path / "keep.txt").write_text("ok", encoding="utf-8")
    (tmp_path / "skip.tmp").write_text("tmp", encoding="utf-8")

    scan = scan_local_path(str(tmp_path), "drive", ["*.tmp"])
    assert "keep.txt" in scan.entries
    assert "$RECYCLE.BIN" not in scan.entries
    assert "System Volume Information" not in scan.entries
    assert ".syncpulse_backup" not in scan.entries
    assert "skip.tmp" not in scan.entries


def test_single_file_scan_missing_target(tmp_path: Path) -> None:
    src = tmp_path / "报告.txt"
    dst = tmp_path / "目标报告.txt"
    src.write_text("hello world", encoding="utf-8")

    left_ep = LocalEndpoint(EndpointConfig(target_kind="file", path=str(src)))
    right_ep = LocalEndpoint(EndpointConfig(target_kind="file", path=str(dst)))

    items, warnings = compare_endpoints(left_ep, right_ep, [], strategy="mirror_left")
    assert warnings == []
    assert len(items) == 1
    assert items[0].rel_path == SINGLE_FILE_KEY
    assert items[0].status == "left_only"
    assert items[0].action == "copy_left_to_right"
    assert items[0].display_name == "报告.txt"


def test_smart_mode_lazy_sha256_detects_identical(tmp_path: Path) -> None:
    left = tmp_path / "L"
    right = tmp_path / "R"
    left.mkdir()
    right.mkdir()

    f_l = left / "data.bin"
    f_r = right / "data.bin"
    f_l.write_bytes(b"same bytes 123456")
    f_r.write_bytes(b"same bytes 123456")
    os.utime(f_l, (1_700_000_000, 1_700_000_000))
    os.utime(f_r, (1_700_000_999, 1_700_000_999))  # >2s mtime gap

    left_ep = LocalEndpoint(EndpointConfig(path=str(left)))
    right_ep = LocalEndpoint(EndpointConfig(path=str(right)))

    items_smart, _ = compare_endpoints(left_ep, right_ep, [], compare_mode="smart")
    assert items_smart[0].status == "identical"
    assert "SHA-256" in items_smart[0].reason

    items_meta, _ = compare_endpoints(left_ep, right_ep, [], compare_mode="size_mtime")
    assert items_meta[0].status == "modified_right_newer"


def test_strategies_and_overrides(sample_pair: tuple[Path, Path]) -> None:
    left, right = sample_pair
    left_ep = LocalEndpoint(EndpointConfig(path=str(left)))
    right_ep = LocalEndpoint(EndpointConfig(path=str(right)))

    # Mirror left
    items_ml, _ = compare_endpoints(left_ep, right_ep, [], strategy="mirror_left")
    by_path = {i.rel_path: i for i in items_ml}
    assert by_path["仅左侧文件.txt"].action == "copy_left_to_right"
    assert by_path["仅右侧文件.txt"].action == "delete_right"
    assert by_path["docs/newer_right.txt"].action == "copy_left_to_right"

    # Mirror right
    items_mr, _ = compare_endpoints(left_ep, right_ep, [], strategy="mirror_right")
    by_path = {i.rel_path: i for i in items_mr}
    assert by_path["仅左侧文件.txt"].action == "delete_left"
    assert by_path["仅右侧文件.txt"].action == "copy_right_to_left"
    assert by_path["docs/newer_left.txt"].action == "copy_right_to_left"

    # Bidirectional merge
    items_bi, _ = compare_endpoints(left_ep, right_ep, [], strategy="bidirectional_merge")
    by_path = {i.rel_path: i for i in items_bi}
    assert by_path["仅左侧文件.txt"].action == "copy_left_to_right"
    assert by_path["仅右侧文件.txt"].action == "copy_right_to_left"
    assert by_path["docs/newer_left.txt"].action == "copy_left_to_right"
    assert by_path["docs/newer_right.txt"].action == "copy_right_to_left"

    # Per-item override
    assert override_item_action(items_bi, "仅左侧文件.txt", "skip") is True
    assert by_path["仅左侧文件.txt"].action == "skip"

    # Folder batch override
    changed = override_folder_strategy(items_bi, "docs", "mirror_left")
    assert changed >= 3
    assert by_path["docs/newer_right.txt"].action == "copy_left_to_right"

    summary = summarize_plan(items_bi)
    assert summary["copy_left_to_right"] >= 2


def test_normalize_selected_paths_safety_and_collapse() -> None:
    raw = [
        r"Work\2026",
        "Work",
        "work/sub/file.txt",
        "../secret",
        "/etc/passwd",
        r"D:\abs\path",
        "",
        "照片/",
        "照片",
    ]
    result = normalize_selected_paths(raw)
    assert result == ["Work", "照片"]


def test_selective_scan_and_diff_ignore_unchecked(tmp_path: Path) -> None:
    left = tmp_path / "L"
    right = tmp_path / "R"
    (left / "勾选目录").mkdir(parents=True)
    (left / "未勾选目录").mkdir(parents=True)
    (right / "仅右侧未勾选目录").mkdir(parents=True)
    (left / "勾选目录" / "a.txt").write_text("checked dir file", encoding="utf-8")
    (left / "未勾选目录" / "b.txt").write_text("skip me", encoding="utf-8")
    (left / "勾选文件.txt").write_text("checked root file", encoding="utf-8")
    (left / "未勾选文件.txt").write_text("skip root file", encoding="utf-8")
    (right / "仅右侧未勾选目录" / "keep.txt").write_text("do not delete", encoding="utf-8")

    scan = scan_local_path(
        str(left), "drive", [], selected_paths=["勾选目录", "勾选文件.txt"]
    )
    assert "勾选目录" in scan.entries
    assert "勾选目录/a.txt" in scan.entries
    assert "勾选文件.txt" in scan.entries
    assert "未勾选目录" not in scan.entries
    assert "未勾选目录/b.txt" not in scan.entries
    assert "未勾选文件.txt" not in scan.entries

    left_ep = LocalEndpoint(EndpointConfig(target_kind="drive", path=str(left)))
    right_ep = LocalEndpoint(EndpointConfig(target_kind="drive", path=str(right)))
    items, _ = compare_endpoints(
        left_ep,
        right_ep,
        [],
        strategy="mirror_left",
        selected_paths=["勾选目录", "勾选文件.txt"],
    )
    keys = {i.rel_path for i in items}
    assert keys == {"勾选目录", "勾选目录/a.txt", "勾选文件.txt"}
    assert all(i.action == "copy_left_to_right" for i in items)


def test_move_detection_strict_one_to_one_and_baseline_hints(tmp_path: Path) -> None:
    left = tmp_path / "L"
    right = tmp_path / "R"
    (left / "新文件夹").mkdir(parents=True)
    (right / "旧文件夹").mkdir(parents=True)

    # 1. Strict 1:1 moved file (left moved to 新文件夹/报告.pdf)
    payload = b"unique report content " * 50
    (left / "新文件夹" / "报告.pdf").write_bytes(payload)
    (right / "旧文件夹" / "报告.pdf").write_bytes(payload)

    # 2. Empty (0-byte) files must NOT be paired as moved
    (left / "empty_a.txt").write_bytes(b"")
    (right / "empty_b.txt").write_bytes(b"")

    # 3. Duplicate-hash files on one side must NOT be paired as moved
    dup = b"duplicated payload 99999"
    (left / "dup1.bin").write_bytes(dup)
    (left / "dup2.bin").write_bytes(dup)
    (right / "dup_other.bin").write_bytes(dup)

    left_ep = LocalEndpoint(EndpointConfig(path=str(left)))
    right_ep = LocalEndpoint(EndpointConfig(path=str(right)))

    # With baseline showing right path was previously synced -> hint == left_moved
    items, _ = compare_endpoints(
        left_ep,
        right_ep,
        [],
        strategy="bidirectional_merge",
        baseline_paths={"旧文件夹/报告.pdf"},
    )
    moved = [i for i in items if i.status == "moved"]
    assert len(moved) == 1
    m = moved[0]
    assert m.left_rel_path == "新文件夹/报告.pdf"
    assert m.right_rel_path == "旧文件夹/报告.pdf"
    assert m.moved_hint == "left_moved"
    assert m.action == "move_right_to_left_path"

    # Without baseline -> hint == unknown and bidirectional_merge does NOT guess (skips)
    items_nobase, _ = compare_endpoints(
        left_ep, right_ep, [], strategy="bidirectional_merge", baseline_paths=set()
    )
    moved_nb = [i for i in items_nobase if i.status == "moved"]
    assert len(moved_nb) == 1
    assert moved_nb[0].moved_hint == "unknown"
    assert moved_nb[0].action == "skip"

    # Empty & duplicate files stay left_only/right_only
    by_path = {i.rel_path: i for i in items}
    assert by_path["empty_a.txt"].status == "left_only"
    assert by_path["empty_b.txt"].status == "right_only"
    assert by_path["dup1.bin"].status == "left_only"
    assert by_path["dup2.bin"].status == "left_only"
    assert by_path["dup_other.bin"].status == "right_only"


def test_backup_only_strategies_never_delete(sample_pair: tuple[Path, Path]) -> None:
    left, right = sample_pair
    left_ep = LocalEndpoint(EndpointConfig(path=str(left)))
    right_ep = LocalEndpoint(EndpointConfig(path=str(right)))

    items_blr, _ = compare_endpoints(left_ep, right_ep, [], strategy="backup_left_to_right")
    by_path_lr = {i.rel_path: i for i in items_blr}
    assert by_path_lr["仅左侧文件.txt"].action == "copy_left_to_right"
    assert by_path_lr["docs/newer_right.txt"].action == "copy_left_to_right"
    assert by_path_lr["仅右侧文件.txt"].action == "skip"
    assert by_path_lr["empty_right"].action == "skip"
    assert not any(i.action in ("delete_left", "delete_right") for i in items_blr)

    items_brl, _ = compare_endpoints(left_ep, right_ep, [], strategy="backup_right_to_left")
    by_path_rl = {i.rel_path: i for i in items_brl}
    assert by_path_rl["仅右侧文件.txt"].action == "copy_right_to_left"
    assert by_path_rl["docs/newer_left.txt"].action == "copy_right_to_left"
    assert by_path_rl["仅左侧文件.txt"].action == "skip"
    assert by_path_rl["empty_left"].action == "skip"
    assert not any(i.action in ("delete_left", "delete_right") for i in items_brl)

    # Folder override respects backup-only
    override_folder_strategy(items_brl, "docs", "backup_left_to_right")
    assert by_path_rl["docs/newer_left.txt"].action == "copy_left_to_right"
    assert not any(i.action in ("delete_left", "delete_right") for i in items_brl)

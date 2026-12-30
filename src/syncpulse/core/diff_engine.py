"""Two-sided comparison engine, strategy rules, and per-item/folder overrides."""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from syncpulse.core.endpoints import SyncEndpoint
from syncpulse.core.models import (
    SINGLE_FILE_KEY,
    CompareMode,
    DiffAction,
    DiffItem,
    DiffStatus,
    EndpointConfig,
    FileEntry,
    MovedHint,
    StrategyChoice,
)

logger = logging.getLogger(__name__)
MTIME_TOLERANCE_SECONDS = 2.0


def _compare_pair(
    left_ep: SyncEndpoint,
    right_ep: SyncEndpoint,
    rel_path: str,
    left_entry: FileEntry | None,
    right_entry: FileEntry | None,
    compare_mode: CompareMode,
) -> tuple[DiffStatus, str]:
    if left_entry is not None and right_entry is None:
        return "left_only", "仅左侧存在"
    if left_entry is None and right_entry is not None:
        return "right_only", "仅右侧存在"

    assert left_entry is not None and right_entry is not None

    if left_entry.is_dir and right_entry.is_dir:
        return "identical", "双方均存在目录"
    if left_entry.is_dir != right_entry.is_dir:
        return "modified_conflict", "一侧为目录、另一侧为文件"

    # Both sides are regular files
    if left_entry.size != right_entry.size:
        if left_entry.mtime > right_entry.mtime + MTIME_TOLERANCE_SECONDS:
            return "modified_left_newer", "大小不同（左侧较新）"
        if right_entry.mtime > left_entry.mtime + MTIME_TOLERANCE_SECONDS:
            return "modified_right_newer", "大小不同（右侧较新）"
        return "modified_conflict", "大小不同且时间接近"

    # Sizes match
    mtime_diff = abs(left_entry.mtime - right_entry.mtime)
    if compare_mode == "size_mtime":
        if mtime_diff <= MTIME_TOLERANCE_SECONDS:
            return "identical", "大小与时间一致"
        if left_entry.mtime > right_entry.mtime:
            return "modified_left_newer", "时间不同（左侧较新）"
        return "modified_right_newer", "时间不同（右侧较新）"

    if compare_mode == "smart" and mtime_diff <= MTIME_TOLERANCE_SECONDS:
        return "identical", "大小与时间一致"

    # Lazy SHA-256 verification (smart with mtime diff > 2s, or explicit hash mode)
    left_hash = left_entry.sha256 or left_ep.get_file_hash(rel_path)
    right_hash = right_entry.sha256 or right_ep.get_file_hash(rel_path)
    left_entry.sha256 = left_hash
    right_entry.sha256 = right_hash

    if left_hash == right_hash:
        return "identical", "SHA-256 内容一致"
    if left_entry.mtime > right_entry.mtime + MTIME_TOLERANCE_SECONDS:
        return "modified_left_newer", "哈希不同（左侧较新）"
    if right_entry.mtime > left_entry.mtime + MTIME_TOLERANCE_SECONDS:
        return "modified_right_newer", "哈希不同（右侧较新）"
    return "modified_conflict", "哈希不同且时间接近"


def _action_for_status(
    status: DiffStatus, strategy: StrategyChoice, moved_hint: MovedHint = ""
) -> DiffAction:
    if strategy == "skip_all" or status == "identical":
        return "skip"
    if status == "moved":
        if strategy in ("mirror_left", "backup_left_to_right"):
            return "move_right_to_left_path"
        if strategy in ("mirror_right", "backup_right_to_left"):
            return "move_left_to_right_path"
        # bidirectional_merge: only follow baseline hint, NEVER guess when unknown
        if moved_hint == "left_moved":
            return "move_right_to_left_path"
        if moved_hint == "right_moved":
            return "move_left_to_right_path"
        return "skip"
    if strategy == "backup_left_to_right":
        if status in ("left_only", "modified_left_newer", "modified_right_newer", "modified_conflict"):
            return "copy_left_to_right"
        # Backup-only NEVER deletes files that exist only on the destination side
        return "skip"
    if strategy == "backup_right_to_left":
        if status in ("right_only", "modified_left_newer", "modified_right_newer", "modified_conflict"):
            return "copy_right_to_left"
        # Backup-only NEVER deletes files that exist only on the destination side
        return "skip"
    if strategy == "mirror_left":
        if status in ("left_only", "modified_left_newer", "modified_right_newer", "modified_conflict"):
            return "copy_left_to_right"
        if status == "right_only":
            return "delete_right"
        return "skip"
    if strategy == "mirror_right":
        if status in ("right_only", "modified_left_newer", "modified_right_newer", "modified_conflict"):
            return "copy_right_to_left"
        if status == "left_only":
            return "delete_left"
        return "skip"
    # bidirectional_merge
    if status == "left_only":
        return "copy_left_to_right"
    if status == "right_only":
        return "copy_right_to_left"
    if status == "modified_left_newer":
        return "copy_left_to_right"
    if status == "modified_right_newer":
        return "copy_right_to_left"
    return "skip"


def apply_strategy(items: list[DiffItem], strategy: StrategyChoice) -> list[DiffItem]:
    """Apply a preset strategy across all diff items in place and return them."""
    for item in items:
        item.action = _action_for_status(item.status, strategy, item.moved_hint)
    return items


def override_item_action(items: list[DiffItem], rel_path: str, action: DiffAction) -> bool:
    """Manually override the action for a single diff item."""
    for item in items:
        if item.rel_path == rel_path:
            item.action = action
            return True
    return False


def override_folder_strategy(
    items: list[DiffItem],
    folder_prefix: str,
    strategy: StrategyChoice,
) -> int:
    """Apply a strategy to every item inside ``folder_prefix`` (including itself).

    Returns the number of items updated.
    """
    prefix = folder_prefix.replace("\\", "/").strip("/")
    if not prefix:
        return 0
    matched = 0
    prefix_slash = f"{prefix}/"
    for item in items:
        if item.status == "moved":
            l_norm = item.left_rel_path.replace("\\", "/").strip("/")
            r_norm = item.right_rel_path.replace("\\", "/").strip("/")
            in_left = l_norm == prefix or l_norm.startswith(prefix_slash)
            in_right = r_norm == prefix or r_norm.startswith(prefix_slash)
            if in_left or in_right:
                item.action = _action_for_status(item.status, strategy, item.moved_hint)
                matched += 1
            continue
        norm_rel = item.rel_path.replace("\\", "/").strip("/")
        if norm_rel == prefix or norm_rel.startswith(prefix_slash):
            item.action = _action_for_status(item.status, strategy, item.moved_hint)
            matched += 1
    return matched


def _detect_moved_items(
    left_ep: SyncEndpoint,
    right_ep: SyncEndpoint,
    items: list[DiffItem],
    baseline_paths: set[str] | None,
    warnings: list[str],
    cancel_event: threading.Event | None = None,
) -> list[DiffItem]:
    """Detect strict 1-to-1 SHA-256 matches between ``left_only`` and ``right_only`` files.

    Skips empty files (size == 0), directories, single-file keys, and duplicate
    identical-content files so we never falsely pair or move distinct copies.
    """
    left_candidates: dict[int, list[DiffItem]] = {}
    right_candidates: dict[int, list[DiffItem]] = {}

    for item in items:
        if item.is_dir or item.rel_path == SINGLE_FILE_KEY:
            continue
        if item.status == "left_only" and item.left_entry is not None and item.left_entry.size > 0:
            left_candidates.setdefault(item.left_entry.size, []).append(item)
        elif (
            item.status == "right_only"
            and item.right_entry is not None
            and item.right_entry.size > 0
        ):
            right_candidates.setdefault(item.right_entry.size, []).append(item)

    shared_sizes = set(left_candidates.keys()) & set(right_candidates.keys())
    if not shared_sizes:
        return items

    left_by_hash: dict[str, list[DiffItem]] = {}
    right_by_hash: dict[str, list[DiffItem]] = {}

    for size in shared_sizes:
        for l_item in left_candidates[size]:
            if cancel_event is not None and cancel_event.is_set():
                return items
            assert l_item.left_entry is not None
            try:
                digest = l_item.left_entry.sha256 or left_ep.get_file_hash(l_item.rel_path)
                l_item.left_entry.sha256 = digest
                left_by_hash.setdefault(digest, []).append(l_item)
            except Exception as exc:
                warnings.append(f"移动检测计算左侧哈希失败 {l_item.rel_path}: {exc}")

        for r_item in right_candidates[size]:
            if cancel_event is not None and cancel_event.is_set():
                return items
            assert r_item.right_entry is not None
            try:
                digest = r_item.right_entry.sha256 or right_ep.get_file_hash(r_item.rel_path)
                r_item.right_entry.sha256 = digest
                right_by_hash.setdefault(digest, []).append(r_item)
            except Exception as exc:
                warnings.append(f"移动检测计算右侧哈希失败 {r_item.rel_path}: {exc}")

    baseline_lower = {p.replace("\\", "/").strip("/").lower() for p in (baseline_paths or set())}
    paired_remove_keys: set[str] = set()
    moved_items: list[DiffItem] = []

    for digest in sorted(set(left_by_hash.keys()) & set(right_by_hash.keys())):
        l_group = left_by_hash[digest]
        r_group = right_by_hash[digest]
        # Strict 1-to-1 match only: never auto-pair duplicate identical files
        if len(l_group) != 1 or len(r_group) != 1:
            continue
        l_item = l_group[0]
        r_item = r_group[0]
        if l_item.rel_path == r_item.rel_path:
            continue

        l_in_base = l_item.rel_path.replace("\\", "/").strip("/").lower() in baseline_lower
        r_in_base = r_item.rel_path.replace("\\", "/").strip("/").lower() in baseline_lower
        if l_in_base and not r_in_base:
            hint: MovedHint = "right_moved"
            reason = "内容完全一致（SHA-256相同）；上次同步在左侧位置，疑似右侧已移动"
        elif r_in_base and not l_in_base:
            hint = "left_moved"
            reason = "内容完全一致（SHA-256相同）；上次同步在右侧位置，疑似左侧已移动"
        else:
            hint = "unknown"
            reason = "内容完全一致（SHA-256相同）但两端存放位置不同，请确认以哪边为准"

        paired_remove_keys.add(l_item.rel_path)
        paired_remove_keys.add(r_item.rel_path)
        moved_items.append(
            DiffItem(
                rel_path=f"{l_item.rel_path} => {r_item.rel_path}",
                display_name=f"左: {l_item.rel_path}  ←→  右: {r_item.rel_path}",
                is_dir=False,
                status="moved",
                left_entry=l_item.left_entry,
                right_entry=r_item.right_entry,
                action="skip",
                reason=reason,
                left_rel_path=l_item.rel_path,
                right_rel_path=r_item.rel_path,
                moved_hint=hint,
                sha256=digest,
            )
        )

    if not moved_items:
        return items

    kept = [i for i in items if not (i.status in ("left_only", "right_only") and i.rel_path in paired_remove_keys)]
    kept.extend(moved_items)
    kept.sort(key=lambda i: i.rel_path.lower())
    return kept


def should_scan_destination_full(
    left_cfg: EndpointConfig,
    right_cfg: EndpointConfig,
    strategy: StrategyChoice,
    selected_paths: list[str] | None,
) -> bool:
    """Return True when mirroring selected items from a drive into a dedicated target folder.

    In that case, scanning the entire destination folder ensures leftover old files/folders
    outside ``selected_paths`` are detected and cleaned up, while whole-drive destinations
    (``target_kind == "drive"``) remain strictly protected.
    """
    if not selected_paths:
        return False
    if strategy == "mirror_left":
        return left_cfg.target_kind == "drive" and right_cfg.target_kind == "directory"
    if strategy == "mirror_right":
        return right_cfg.target_kind == "drive" and left_cfg.target_kind == "directory"
    return False


def compare_endpoints(
    left_ep: SyncEndpoint,
    right_ep: SyncEndpoint,
    ignore_patterns: list[str],
    compare_mode: CompareMode = "smart",
    strategy: StrategyChoice = "mirror_left",
    cancel_event: threading.Event | None = None,
    selected_paths: list[str] | None = None,
    baseline_paths: set[str] | None = None,
    detect_moves: bool = True,
    scan_destination_full: bool = False,
) -> tuple[list[DiffItem], list[str]]:
    """Scan both endpoints concurrently, compare entries, and apply the initial strategy."""
    t0 = time.monotonic()
    compute_hash = compare_mode == "hash"
    left_selected = selected_paths
    right_selected = selected_paths
    if scan_destination_full and selected_paths:
        if strategy == "mirror_left":
            right_selected = None
        elif strategy == "mirror_right":
            left_selected = None

    logger.info(
        "开始扫描对比 | 模式=%s | 策略=%s | 移动检测=%s | 局部勾选=%d 项 | 目标全扫=%s",
        compare_mode,
        strategy,
        detect_moves,
        len(selected_paths or []),
        scan_destination_full,
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_left = pool.submit(
            left_ep.scan,
            ignore_patterns=ignore_patterns,
            compute_hash=compute_hash,
            cancel_event=cancel_event,
            selected_paths=left_selected,
        )
        fut_right = pool.submit(
            right_ep.scan,
            ignore_patterns=ignore_patterns,
            compute_hash=compute_hash,
            cancel_event=cancel_event,
            selected_paths=right_selected,
        )
        left_scan = fut_left.result()
        right_scan = fut_right.result()

    warnings = [f"[左侧] {w}" for w in left_scan.warnings] + [
        f"[右侧] {w}" for w in right_scan.warnings
    ]

    all_keys = sorted(set(left_scan.entries.keys()) | set(right_scan.entries.keys()))
    items: list[DiffItem] = []
    for rel_path in all_keys:
        if cancel_event is not None and cancel_event.is_set():
            break
        left_entry = left_scan.entries.get(rel_path)
        right_entry = right_scan.entries.get(rel_path)
        try:
            status, reason = _compare_pair(
                left_ep, right_ep, rel_path, left_entry, right_entry, compare_mode
            )
        except Exception as exc:
            status = "modified_conflict"
            reason = f"校验失败: {exc}"
            warnings.append(f"对比 {rel_path} 时出错: {exc}")
            logger.warning("对比条目异常 %s: %s", rel_path, exc)

        is_dir = bool(
            (left_entry.is_dir if left_entry is not None else False)
            or (right_entry.is_dir if right_entry is not None else False)
        )
        if rel_path == SINGLE_FILE_KEY:
            display_name = left_scan.root_name or right_scan.root_name or rel_path
        else:
            display_name = rel_path

        items.append(
            DiffItem(
                rel_path=rel_path,
                display_name=display_name,
                is_dir=is_dir,
                status=status,
                left_entry=left_entry,
                right_entry=right_entry,
                action="skip",
                reason=reason,
            )
        )

    if (
        detect_moves
        and left_scan.target_kind != "file"
        and right_scan.target_kind != "file"
        and not (cancel_event is not None and cancel_event.is_set())
    ):
        items = _detect_moved_items(
            left_ep=left_ep,
            right_ep=right_ep,
            items=items,
            baseline_paths=baseline_paths,
            warnings=warnings,
            cancel_event=cancel_event,
        )

    apply_strategy(items, strategy)
    logger.info(
        "扫描对比完成 | 耗时=%.2fs | 左侧=%d | 右侧=%d | 对比条目=%d | 警告=%d",
        time.monotonic() - t0,
        len(left_scan.entries),
        len(right_scan.entries),
        len(items),
        len(warnings),
    )
    return items, warnings


def summarize_plan(items: list[DiffItem]) -> dict[str, Any]:
    """Summarize counts by status and planned action plus total transfer bytes."""
    summary: dict[str, Any] = {
        "total_items": len(items),
        "left_only": 0,
        "right_only": 0,
        "modified": 0,
        "conflict": 0,
        "moved": 0,
        "identical": 0,
        "copy_left_to_right": 0,
        "copy_right_to_left": 0,
        "delete_left": 0,
        "delete_right": 0,
        "move_right_to_left_path": 0,
        "move_left_to_right_path": 0,
        "skip": 0,
        "bytes_to_transfer": 0,
    }
    for item in items:
        if item.status == "left_only":
            summary["left_only"] += 1
        elif item.status == "right_only":
            summary["right_only"] += 1
        elif item.status in ("modified_left_newer", "modified_right_newer"):
            summary["modified"] += 1
        elif item.status == "modified_conflict":
            summary["conflict"] += 1
        elif item.status == "moved":
            summary["moved"] += 1
        else:
            summary["identical"] += 1

        summary[item.action] += 1
        if item.action == "copy_left_to_right" and not item.is_dir and item.left_entry:
            summary["bytes_to_transfer"] += item.left_entry.size
        elif item.action == "copy_right_to_left" and not item.is_dir and item.right_entry:
            summary["bytes_to_transfer"] += item.right_entry.size

    return summary

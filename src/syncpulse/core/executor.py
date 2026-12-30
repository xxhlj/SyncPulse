"""Phased sync executor: mkdir top-down, inplace move, concurrent stream copy, bottom-up delete."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed

import httpx

from syncpulse.core.endpoints import DEFAULT_CHUNK_SIZE, SyncEndpoint
from syncpulse.core.models import (
    MAX_RECORDED_OPERATIONS,
    DiffAction,
    DiffItem,
    SyncOperationRecord,
    SyncProgress,
    SyncResult,
    SyncTask,
    utc_now_iso,
)

logger = logging.getLogger(__name__)
DEFAULT_MAX_WORKERS = 4


class _SyncCancelled(Exception):
    """Internal signal thrown when cancellation is requested mid-transfer."""


def _depth_key(item: DiffItem) -> tuple[int, str]:
    return (item.rel_path.count("/"), item.rel_path)


def _partition_collapsible_deletes(
    all_items: list[DiffItem],
    delete_files: list[DiffItem],
    delete_dirs: list[DiffItem],
    delete_action: DiffAction,
) -> tuple[list[tuple[DiffItem, list[DiffItem], list[DiffItem]]], list[DiffItem], list[DiffItem]]:
    """Group wholly-deleted directory subtrees so they can be deleted in one shot.

    A directory ``D`` is collapsible only if NO item inside ``D/`` in ``all_items``
    has an action other than ``delete_action`` (e.g. a user-overridden ``skip``).
    Returns ``(whole_dir_groups, remaining_files, remaining_dirs)`` where each group is
    ``(dir_item, descendant_files, descendant_dirs)`` for safe fallback on error.
    """
    if not delete_dirs:
        return [], list(delete_files), []

    protected_prefixes: list[str] = []
    for item in all_items:
        if item.action != delete_action:
            norm = item.rel_path.replace("\\", "/").strip("/").lower()
            if norm:
                protected_prefixes.append(norm)

    def _has_protected_descendant(dir_norm: str) -> bool:
        prefix = f"{dir_norm}/"
        return any(p == dir_norm or p.startswith(prefix) for p in protected_prefixes)

    # Sort top-down so outer wholly-deleted dirs absorb nested subdirs
    dirs_top_down = sorted(delete_dirs, key=_depth_key)
    selected_roots: list[tuple[str, DiffItem]] = []
    for d_item in dirs_top_down:
        d_norm = d_item.rel_path.replace("\\", "/").strip("/").lower()
        if not d_norm or _has_protected_descendant(d_norm):
            continue
        if any(d_norm.startswith(f"{anc}/") for anc, _ in selected_roots):
            continue
        selected_roots.append((d_norm, d_item))

    if not selected_roots:
        return [], list(delete_files), list(delete_dirs)

    desc_files_by_root: dict[str, list[DiffItem]] = {k: [] for k, _ in selected_roots}
    desc_dirs_by_root: dict[str, list[DiffItem]] = {k: [] for k, _ in selected_roots}
    remaining_files: list[DiffItem] = []
    remaining_dirs: list[DiffItem] = []

    for f_item in delete_files:
        f_norm = f_item.rel_path.replace("\\", "/").strip("/").lower()
        owner = next((anc for anc, _ in selected_roots if f_norm.startswith(f"{anc}/")), None)
        if owner is not None:
            desc_files_by_root[owner].append(f_item)
        else:
            remaining_files.append(f_item)

    root_keys = {k for k, _ in selected_roots}
    for d_item in delete_dirs:
        d_norm = d_item.rel_path.replace("\\", "/").strip("/").lower()
        if d_norm in root_keys:
            continue
        owner = next((anc for anc, _ in selected_roots if d_norm.startswith(f"{anc}/")), None)
        if owner is not None:
            desc_dirs_by_root[owner].append(d_item)
        else:
            remaining_dirs.append(d_item)

    groups = [
        (
            d_item,
            desc_files_by_root[d_norm],
            sorted(desc_dirs_by_root[d_norm], key=_depth_key, reverse=True),
        )
        for d_norm, d_item in selected_roots
    ]
    return groups, remaining_files, remaining_dirs


def execute_diff_items(
    task: SyncTask,
    left_ep: SyncEndpoint,
    right_ep: SyncEndpoint,
    items: list[DiffItem],
    progress_cb: Callable[[SyncProgress], None] | None = None,
    cancel_event: threading.Event | None = None,
    max_workers: int = DEFAULT_MAX_WORKERS,
) -> SyncResult:
    """Execute user-approved diff actions safely across both endpoints."""
    workers = max(1, min(8, int(max_workers)))
    t0 = time.monotonic()
    started_at = utc_now_iso()
    result = SyncResult(task_id=task.id, started_at=started_at, finished_at=started_at)
    lock = threading.Lock()

    active_items = [item for item in items if item.action != "skip"]
    result.skipped = len(items) - len(active_items)

    # Phase partitions
    mkdirs_lr = sorted(
        [i for i in active_items if i.action == "copy_left_to_right" and i.is_dir],
        key=_depth_key,
    )
    mkdirs_rl = sorted(
        [i for i in active_items if i.action == "copy_right_to_left" and i.is_dir],
        key=_depth_key,
    )
    moves_r_to_l_path = [i for i in active_items if i.action == "move_right_to_left_path"]
    moves_l_to_r_path = [i for i in active_items if i.action == "move_left_to_right_path"]
    copies_lr = [i for i in active_items if i.action == "copy_left_to_right" and not i.is_dir]
    copies_rl = [i for i in active_items if i.action == "copy_right_to_left" and not i.is_dir]

    delete_files_r = [i for i in active_items if i.action == "delete_right" and not i.is_dir]
    delete_dirs_r = sorted(
        [i for i in active_items if i.action == "delete_right" and i.is_dir],
        key=_depth_key,
        reverse=True,
    )
    delete_files_l = [i for i in active_items if i.action == "delete_left" and not i.is_dir]
    delete_dirs_l = sorted(
        [i for i in active_items if i.action == "delete_left" and i.is_dir],
        key=_depth_key,
        reverse=True,
    )

    total_ops = (
        len(mkdirs_lr)
        + len(mkdirs_rl)
        + len(moves_r_to_l_path)
        + len(moves_l_to_r_path)
        + len(copies_lr)
        + len(copies_rl)
        + len(delete_files_r)
        + len(delete_dirs_r)
        + len(delete_files_l)
        + len(delete_dirs_l)
    )
    bytes_total = sum(i.left_entry.size for i in copies_lr if i.left_entry) + sum(
        i.right_entry.size for i in copies_rl if i.right_entry
    )

    done_ops = 0
    bytes_done = 0
    logger.info(
        "开始执行同步 | 任务=%s | 策略=%s | 操作数=%d | 待传输=%dB | 并发=%d",
        task.name,
        task.default_strategy,
        total_ops,
        bytes_total,
        workers,
    )

    def _record_op_unlocked(
        item: DiffItem,
        action: DiffAction,
        size: int,
        success: bool,
        detail: str = "",
    ) -> None:
        if len(result.operations) >= MAX_RECORDED_OPERATIONS:
            result.operations_truncated = True
            return
        result.operations.append(
            SyncOperationRecord(
                rel_path=item.rel_path,
                display_name=item.display_name,
                is_dir=item.is_dir,
                action=action,
                size=max(0, size),
                success=success,
                detail=detail,
            )
        )

    def _record_op(
        item: DiffItem,
        action: DiffAction,
        size: int,
        success: bool,
        detail: str = "",
    ) -> None:
        with lock:
            _record_op_unlocked(item, action, size, success, detail)

    def _emit_unlocked(phase: str, current_path: str) -> None:
        if progress_cb is not None:
            progress_cb(
                SyncProgress(
                    phase=phase,
                    current_index=done_ops,
                    total_items=total_ops,
                    current_path=current_path,
                    bytes_done=bytes_done,
                    bytes_total=bytes_total,
                )
            )

    def _emit(phase: str, current_path: str) -> None:
        with lock:
            _emit_unlocked(phase, current_path)

    def _check_cancel() -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise _SyncCancelled()

    def _copy_file(
        src_ep: SyncEndpoint,
        dst_ep: SyncEndpoint,
        src_rel: str,
        dst_rel: str,
        display_name: str,
        phase: str,
        mtime: float | None,
    ) -> int:
        nonlocal bytes_done
        attempt_bytes = 0
        last_emitted = 0

        def _chunk_iter() -> Iterator[bytes]:
            nonlocal bytes_done, attempt_bytes, last_emitted
            for chunk in src_ep.read_chunks(src_rel, DEFAULT_CHUNK_SIZE):
                _check_cancel()
                chunk_len = len(chunk)
                attempt_bytes += chunk_len
                with lock:
                    bytes_done += chunk_len
                    should_emit = (bytes_done - last_emitted) >= DEFAULT_CHUNK_SIZE
                    if should_emit:
                        last_emitted = bytes_done
                        _emit_unlocked(phase, display_name)
                yield chunk

        try:
            written = dst_ep.write_chunks(dst_rel, _chunk_iter(), mtime=mtime)
            return written
        except Exception:
            if attempt_bytes:
                with lock:
                    bytes_done = max(0, bytes_done - attempt_bytes)
            raise

    def _execute_move_with_fallback(
        target_ep: SyncEndpoint,
        src_rel: str,
        dst_rel: str,
        item: DiffItem,
        action: DiffAction,
        side_label: str,
        mtime: float | None,
        size: int,
    ) -> tuple[bool, int, str]:
        """Try zero-retransfer in-place move; fall back to copy+delete only for old peers."""
        try:
            target_ep.move_entry(src_rel, dst_rel)
            return True, 0, f"{side_label}已原地移动：{src_rel} → {dst_rel}（零重传）"
        except NotImplementedError:
            # Older LAN peer without /api/v1/move: safe copy-then-delete on same endpoint
            written = _copy_file(
                target_ep, target_ep, src_rel, dst_rel, item.display_name, f"兼容移动 {side_label}", mtime
            )
            note = target_ep.delete_entry(src_rel, False, task.delete_policy)
            msg = f"对端版本较旧，已回退为复制+删除：{src_rel} → {dst_rel}"
            if note:
                msg += f"（{note}）"
            return True, written, msg

    def _copy_worker(
        src_ep: SyncEndpoint,
        dst_ep: SyncEndpoint,
        item: DiffItem,
        direction: str,
    ) -> None:
        nonlocal done_ops
        _check_cancel()
        phase = "复制 左 → 右" if direction == "lr" else "复制 右 → 左"
        action: DiffAction = "copy_left_to_right" if direction == "lr" else "copy_right_to_left"
        entry = item.left_entry if direction == "lr" else item.right_entry
        mtime = entry.mtime if entry else None
        expected_size = entry.size if entry else 0
        try:
            written = 0
            last_exc: Exception | None = None
            for attempt in range(3):
                try:
                    written = _copy_file(
                        src_ep, dst_ep, item.rel_path, item.rel_path, item.display_name, phase, mtime
                    )
                    last_exc = None
                    break
                except _SyncCancelled:
                    raise
                except (httpx.TransportError, ConnectionResetError, BrokenPipeError) as exc:
                    last_exc = exc
                    if attempt < 2:
                        logger.warning(
                            "传输中断，准备重试 (%d/2) %s: %s", attempt + 1, item.display_name, exc
                        )
                        time.sleep(0.05 * (attempt + 1))
                        continue
                    raise
            if last_exc is not None:
                raise last_exc
            with lock:
                done_ops += 1
                if direction == "lr":
                    result.copied_left_to_right += 1
                    _record_op_unlocked(item, action, written, True, "已复制到右侧")
                else:
                    result.copied_right_to_left += 1
                    _record_op_unlocked(item, action, written, True, "已复制到左侧")
                result.bytes_transferred += written
                _emit_unlocked(phase, item.display_name)
        except _SyncCancelled:
            raise
        except Exception as exc:
            with lock:
                done_ops += 1
                label = "复制左→右失败" if direction == "lr" else "复制右→左失败"
                result.errors.append(f"{label} {item.display_name}: {exc}")
                logger.error("%s %s: %s", label, item.display_name, exc)
                _record_op_unlocked(item, action, expected_size, False, str(exc))
                _emit_unlocked(phase, item.display_name)

    try:
        # Phase 1: create directories top-down
        for item in mkdirs_lr:
            _check_cancel()
            done_ops += 1
            _emit("创建右侧目录", item.display_name)
            try:
                right_ep.ensure_dir(item.rel_path)
                result.copied_left_to_right += 1
                _record_op(item, "copy_left_to_right", 0, True, "已创建目录")
            except Exception as exc:
                result.errors.append(f"创建右侧目录失败 {item.display_name}: {exc}")
                logger.error("创建右侧目录失败 %s: %s", item.display_name, exc)
                _record_op(item, "copy_left_to_right", 0, False, str(exc))

        for item in mkdirs_rl:
            _check_cancel()
            done_ops += 1
            _emit("创建左侧目录", item.display_name)
            try:
                left_ep.ensure_dir(item.rel_path)
                result.copied_right_to_left += 1
                _record_op(item, "copy_right_to_left", 0, True, "已创建目录")
            except Exception as exc:
                result.errors.append(f"创建左侧目录失败 {item.display_name}: {exc}")
                logger.error("创建左侧目录失败 %s: %s", item.display_name, exc)
                _record_op(item, "copy_right_to_left", 0, False, str(exc))

        # Phase 1.5: in-place move/rename (zero retransfer)
        for item in moves_r_to_l_path:
            _check_cancel()
            done_ops += 1
            _emit("移动右侧至左侧位置", item.display_name)
            sz = item.right_entry.size if item.right_entry else 0
            mtime = item.right_entry.mtime if item.right_entry else None
            try:
                _ok, written, detail = _execute_move_with_fallback(
                    right_ep,
                    item.right_rel_path,
                    item.left_rel_path,
                    item,
                    "move_right_to_left_path",
                    "右侧",
                    mtime,
                    sz,
                )
                result.moved_right += 1
                result.bytes_transferred += written
                if written > 0:
                    result.notes.append(f"{item.display_name}: {detail}")
                _record_op(item, "move_right_to_left_path", sz, True, detail)
            except _SyncCancelled:
                raise
            except Exception as exc:
                result.errors.append(f"移动右侧失败 {item.display_name}: {exc}")
                logger.error("移动右侧失败 %s: %s", item.display_name, exc)
                _record_op(item, "move_right_to_left_path", sz, False, str(exc))

        for item in moves_l_to_r_path:
            _check_cancel()
            done_ops += 1
            _emit("移动左侧至右侧位置", item.display_name)
            sz = item.left_entry.size if item.left_entry else 0
            mtime = item.left_entry.mtime if item.left_entry else None
            try:
                _ok, written, detail = _execute_move_with_fallback(
                    left_ep,
                    item.left_rel_path,
                    item.right_rel_path,
                    item,
                    "move_left_to_right_path",
                    "左侧",
                    mtime,
                    sz,
                )
                result.moved_left += 1
                result.bytes_transferred += written
                if written > 0:
                    result.notes.append(f"{item.display_name}: {detail}")
                _record_op(item, "move_left_to_right_path", sz, True, detail)
            except _SyncCancelled:
                raise
            except Exception as exc:
                result.errors.append(f"移动左侧失败 {item.display_name}: {exc}")
                logger.error("移动左侧失败 %s: %s", item.display_name, exc)
                _record_op(item, "move_left_to_right_path", sz, False, str(exc))

        # Phase 2: stream copy files (bounded thread pool for small-file speedup)
        copy_jobs: list[tuple[SyncEndpoint, SyncEndpoint, DiffItem, str]] = [
            (left_ep, right_ep, item, "lr") for item in copies_lr
        ] + [(right_ep, left_ep, item, "rl") for item in copies_rl]

        if copy_jobs:
            if workers == 1 or len(copy_jobs) == 1:
                for src_ep, dst_ep, item, direction in copy_jobs:
                    _copy_worker(src_ep, dst_ep, item, direction)
            else:
                with ThreadPoolExecutor(max_workers=min(workers, len(copy_jobs))) as pool:
                    futures = [
                        pool.submit(_copy_worker, src_ep, dst_ep, item, direction)
                        for src_ep, dst_ep, item, direction in copy_jobs
                    ]
                    cancelled_hit = False
                    for fut in as_completed(futures):
                        try:
                            fut.result()
                        except _SyncCancelled:
                            cancelled_hit = True
                    if cancelled_hit:
                        raise _SyncCancelled()

        # Phase 3: delete wholly-deleted subtrees first (fast), then remaining files & dirs bottom-up
        whole_r, rem_files_r, rem_dirs_r = _partition_collapsible_deletes(
            items, delete_files_r, delete_dirs_r, "delete_right"
        )
        for dir_item, sub_files, sub_dirs in whole_r:
            _check_cancel()
            sub_count = len(sub_files) + len(sub_dirs)
            _emit("整目录删除右侧", dir_item.display_name)
            try:
                note = right_ep.delete_entry(dir_item.rel_path, True, task.delete_policy)
                done_ops += 1 + sub_count
                result.deleted_right += 1 + sub_count
                if note:
                    result.notes.append(f"{dir_item.display_name}: {note}")
                detail = note or (
                    f"已整目录删除右侧（含 {sub_count} 个子项）" if sub_count else "已删除右侧目录"
                )
                _record_op(dir_item, "delete_right", 0, True, detail)
            except Exception as exc:
                logger.warning(
                    "整目录删除右侧失败，回退逐项删除 %s: %s", dir_item.display_name, exc
                )
                rem_files_r.extend(sub_files)
                rem_dirs_r.extend(sub_dirs)
                rem_dirs_r.append(dir_item)

        rem_dirs_r.sort(key=_depth_key, reverse=True)
        for item in rem_files_r:
            _check_cancel()
            done_ops += 1
            _emit("删除右侧文件", item.display_name)
            sz = item.right_entry.size if item.right_entry else 0
            try:
                note = right_ep.delete_entry(item.rel_path, False, task.delete_policy)
                result.deleted_right += 1
                if note:
                    result.notes.append(f"{item.display_name}: {note}")
                _record_op(item, "delete_right", sz, True, note or "已删除右侧文件")
            except Exception as exc:
                result.errors.append(f"删除右侧文件失败 {item.display_name}: {exc}")
                logger.error("删除右侧文件失败 %s: %s", item.display_name, exc)
                _record_op(item, "delete_right", sz, False, str(exc))

        for item in rem_dirs_r:
            _check_cancel()
            done_ops += 1
            _emit("删除右侧目录", item.display_name)
            try:
                note = right_ep.delete_entry(item.rel_path, True, task.delete_policy)
                result.deleted_right += 1
                if note:
                    result.notes.append(f"{item.display_name}: {note}")
                _record_op(item, "delete_right", 0, True, note or "已删除右侧目录")
            except Exception as exc:
                result.errors.append(f"删除右侧目录失败 {item.display_name}: {exc}")
                logger.error("删除右侧目录失败 %s: %s", item.display_name, exc)
                _record_op(item, "delete_right", 0, False, str(exc))

        whole_l, rem_files_l, rem_dirs_l = _partition_collapsible_deletes(
            items, delete_files_l, delete_dirs_l, "delete_left"
        )
        for dir_item, sub_files, sub_dirs in whole_l:
            _check_cancel()
            sub_count = len(sub_files) + len(sub_dirs)
            _emit("整目录删除左侧", dir_item.display_name)
            try:
                note = left_ep.delete_entry(dir_item.rel_path, True, task.delete_policy)
                done_ops += 1 + sub_count
                result.deleted_left += 1 + sub_count
                if note:
                    result.notes.append(f"{dir_item.display_name}: {note}")
                detail = note or (
                    f"已整目录删除左侧（含 {sub_count} 个子项）" if sub_count else "已删除左侧目录"
                )
                _record_op(dir_item, "delete_left", 0, True, detail)
            except Exception as exc:
                logger.warning(
                    "整目录删除左侧失败，回退逐项删除 %s: %s", dir_item.display_name, exc
                )
                rem_files_l.extend(sub_files)
                rem_dirs_l.extend(sub_dirs)
                rem_dirs_l.append(dir_item)

        rem_dirs_l.sort(key=_depth_key, reverse=True)
        for item in rem_files_l:
            _check_cancel()
            done_ops += 1
            _emit("删除左侧文件", item.display_name)
            sz = item.left_entry.size if item.left_entry else 0
            try:
                note = left_ep.delete_entry(item.rel_path, False, task.delete_policy)
                result.deleted_left += 1
                if note:
                    result.notes.append(f"{item.display_name}: {note}")
                _record_op(item, "delete_left", sz, True, note or "已删除左侧文件")
            except Exception as exc:
                result.errors.append(f"删除左侧文件失败 {item.display_name}: {exc}")
                logger.error("删除左侧文件失败 %s: %s", item.display_name, exc)
                _record_op(item, "delete_left", sz, False, str(exc))

        for item in rem_dirs_l:
            _check_cancel()
            done_ops += 1
            _emit("删除左侧目录", item.display_name)
            try:
                note = left_ep.delete_entry(item.rel_path, True, task.delete_policy)
                result.deleted_left += 1
                if note:
                    result.notes.append(f"{item.display_name}: {note}")
                _record_op(item, "delete_left", 0, True, note or "已删除左侧目录")
            except Exception as exc:
                result.errors.append(f"删除左侧目录失败 {item.display_name}: {exc}")
                logger.error("删除左侧目录失败 %s: %s", item.display_name, exc)
                _record_op(item, "delete_left", 0, False, str(exc))

    except _SyncCancelled:
        result.cancelled = True
        result.success = False
        result.notes.append("同步任务已被用户取消")

    result.finished_at = utc_now_iso()
    if result.errors:
        result.success = False
    elapsed = time.monotonic() - t0
    if result.success:
        logger.info("同步执行完成 | 任务=%s | 耗时=%.2fs | %s", task.name, elapsed, result.summary_text())
    else:
        logger.warning(
            "同步执行结束(含异常/取消) | 任务=%s | 耗时=%.2fs | %s | 错误数=%d",
            task.name,
            elapsed,
            result.summary_text(),
            len(result.errors),
        )
    _emit("完成", "")
    return result

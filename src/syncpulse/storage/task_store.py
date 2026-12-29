"""Persistence for sync tasks (tasks.json) and sync history (history.json)."""

from __future__ import annotations

import csv
import json
import shutil
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Literal

from syncpulse.core.models import SyncHistoryEntry, SyncResult, SyncTask, utc_now_iso
from syncpulse.storage.paths import get_data_dir, write_json_atomic

TASKS_SCHEMA_VERSION = 1
HISTORY_SCHEMA_VERSION = 1
STATE_SCHEMA_VERSION = 1
MAX_HISTORY_ENTRIES = 500


class TaskStore:
    """CRUD persistence for tasks and bounded sync history logs."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self._data_dir = Path(data_dir) if data_dir is not None else get_data_dir()
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._tasks_path = self._data_dir / "tasks.json"
        self._history_path = self._data_dir / "history.json"
        self._state_path = self._data_dir / "sync_state.json"

    @property
    def tasks_path(self) -> Path:
        return self._tasks_path

    @property
    def history_path(self) -> Path:
        return self._history_path

    @property
    def state_path(self) -> Path:
        return self._state_path

    def _backup_corrupt_file(self, path: Path) -> None:
        if not path.exists():
            return
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = path.with_name(f"{path.name}.corrupt.{stamp}")
        try:
            shutil.copy2(path, backup_path)
        except OSError:
            pass

    def _read_tasks_raw(self) -> list[SyncTask]:
        if not self._tasks_path.exists():
            return []
        try:
            raw = json.loads(self._tasks_path.read_text(encoding="utf-8"))
        except Exception:
            self._backup_corrupt_file(self._tasks_path)
            return []
        if not isinstance(raw, dict):
            self._backup_corrupt_file(self._tasks_path)
            return []
        items = raw.get("tasks", [])
        if not isinstance(items, list):
            return []
        valid: list[SyncTask] = []
        for item in items:
            try:
                valid.append(SyncTask.model_validate(item))
            except Exception:
                continue
        return valid

    def _write_tasks_raw(self, tasks: list[SyncTask]) -> None:
        payload = {
            "schema_version": TASKS_SCHEMA_VERSION,
            "tasks": [task.model_dump(mode="json") for task in tasks],
        }
        write_json_atomic(self._tasks_path, payload)

    def list_tasks(self) -> list[SyncTask]:
        return self._read_tasks_raw()

    def get_task(self, task_id: str) -> SyncTask | None:
        for task in self._read_tasks_raw():
            if task.id == task_id:
                return task
        return None

    def upsert_task(self, task: SyncTask) -> SyncTask:
        tasks = self._read_tasks_raw()
        task.updated_at = utc_now_iso()
        replaced = False
        for idx, existing in enumerate(tasks):
            if existing.id == task.id:
                tasks[idx] = task
                replaced = True
                break
        if not replaced:
            tasks.append(task)
        self._write_tasks_raw(tasks)
        return task

    def delete_task(self, task_id: str) -> bool:
        tasks = self._read_tasks_raw()
        remaining = [t for t in tasks if t.id != task_id]
        if len(remaining) == len(tasks):
            return False
        self._write_tasks_raw(remaining)
        self._delete_task_baseline(task_id)
        return True

    def _read_states_raw(self) -> dict[str, list[str]]:
        if not self._state_path.exists():
            return {}
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
        except Exception:
            self._backup_corrupt_file(self._state_path)
            return {}
        if not isinstance(raw, dict):
            self._backup_corrupt_file(self._state_path)
            return {}
        states = raw.get("tasks", {})
        if not isinstance(states, dict):
            return {}
        result: dict[str, list[str]] = {}
        for tid, paths in states.items():
            if isinstance(tid, str) and isinstance(paths, list):
                result[tid] = [p for p in paths if isinstance(p, str)]
        return result

    def _write_states_raw(self, states: dict[str, list[str]]) -> None:
        write_json_atomic(
            self._state_path,
            {"schema_version": STATE_SCHEMA_VERSION, "tasks": states},
        )

    def _delete_task_baseline(self, task_id: str) -> None:
        states = self._read_states_raw()
        if task_id in states:
            states.pop(task_id, None)
            self._write_states_raw(states)

    def get_task_baseline(self, task_id: str) -> set[str]:
        return set(self._read_states_raw().get(task_id, []))

    def save_task_baseline(self, task_id: str, rel_paths: Iterable[str]) -> None:
        states = self._read_states_raw()
        normalized = sorted({p.replace("\\", "/").strip("/") for p in rel_paths if p})
        states[task_id] = normalized
        self._write_states_raw(states)

    def update_last_sync(self, task_id: str, result: SyncResult) -> SyncTask | None:
        tasks = self._read_tasks_raw()
        updated: SyncTask | None = None
        for task in tasks:
            if task.id == task_id:
                task.last_sync_at = result.finished_at
                if result.cancelled:
                    task.last_sync_status = "cancelled"
                elif result.errors:
                    task.last_sync_status = "partial_error"
                else:
                    task.last_sync_status = "success"
                task.last_sync_summary = result.summary_text()
                task.updated_at = utc_now_iso()
                updated = task
                break
        if updated is not None:
            self._write_tasks_raw(tasks)
        return updated

    def list_history(
        self, limit: int | None = None, task_id: str | None = None
    ) -> list[SyncHistoryEntry]:
        if not self._history_path.exists():
            return []
        try:
            raw = json.loads(self._history_path.read_text(encoding="utf-8"))
        except Exception:
            self._backup_corrupt_file(self._history_path)
            return []
        if not isinstance(raw, dict):
            self._backup_corrupt_file(self._history_path)
            return []
        items = raw.get("entries", [])
        if not isinstance(items, list):
            return []
        entries: list[SyncHistoryEntry] = []
        for item in items:
            try:
                entry = SyncHistoryEntry.model_validate(item)
            except Exception:
                continue
            if task_id and entry.task_id != task_id:
                continue
            entries.append(entry)
        if limit is not None and limit >= 0:
            return entries[:limit]
        return entries

    def append_history(self, entry: SyncHistoryEntry) -> SyncHistoryEntry:
        entries = self.list_history()
        entries.insert(0, entry)
        entries = entries[:MAX_HISTORY_ENTRIES]
        payload = {
            "schema_version": HISTORY_SCHEMA_VERSION,
            "entries": [item.model_dump(mode="json") for item in entries],
        }
        write_json_atomic(self._history_path, payload)
        return entry

    def record_sync_result(
        self,
        task: SyncTask,
        result: SyncResult,
        trigger: Literal["manual", "scheduled"] = "manual",
    ) -> SyncHistoryEntry:
        self.update_last_sync(task.id, result)
        entry = SyncHistoryEntry(
            task_id=task.id,
            task_name=task.name,
            started_at=result.started_at,
            finished_at=result.finished_at,
            success=result.success,
            cancelled=result.cancelled,
            copied_left_to_right=result.copied_left_to_right,
            copied_right_to_left=result.copied_right_to_left,
            deleted_left=result.deleted_left,
            deleted_right=result.deleted_right,
            moved_left=result.moved_left,
            moved_right=result.moved_right,
            skipped=result.skipped,
            bytes_transferred=result.bytes_transferred,
            summary=result.summary_text(),
            errors=list(result.errors),
            notes=list(result.notes),
            left_label=task.left.display_label(),
            right_label=task.right.display_label(),
            selected_paths=list(task.selected_paths),
            trigger=trigger,
            operations=list(result.operations),
            operations_truncated=result.operations_truncated,
        )
        return self.append_history(entry)

    def record_sync_failure(
        self,
        task: SyncTask,
        error_message: str,
        trigger: Literal["manual", "scheduled"] = "manual",
    ) -> SyncHistoryEntry:
        now = utc_now_iso()
        failed_result = SyncResult(
            task_id=task.id,
            started_at=now,
            finished_at=now,
            success=False,
            cancelled=False,
            errors=[error_message],
        )
        return self.record_sync_result(task, failed_result, trigger=trigger)

    def export_history_csv(self, dest_path: Path, task_id: str | None = None) -> int:
        entries = self.list_history(task_id=task_id)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        with dest_path.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                [
                    "完成时间",
                    "任务名称",
                    "触发方式",
                    "状态",
                    "左侧",
                    "右侧",
                    "左→右",
                    "右→左",
                    "删除左",
                    "删除右",
                    "跳过",
                    "传输字节",
                    "明细条数",
                    "结果摘要",
                    "错误与备注",
                ]
            )
            for entry in entries:
                if entry.cancelled:
                    status = "已取消"
                elif entry.errors:
                    status = "失败/部分失败"
                else:
                    status = "成功"
                trigger_label = "定时" if entry.trigger == "scheduled" else "手动"
                extra = "; ".join(entry.errors + entry.notes)
                writer.writerow(
                    [
                        entry.finished_at,
                        entry.task_name,
                        trigger_label,
                        status,
                        entry.left_label,
                        entry.right_label,
                        entry.copied_left_to_right,
                        entry.copied_right_to_left,
                        entry.deleted_left,
                        entry.deleted_right,
                        entry.skipped,
                        entry.bytes_transferred,
                        len(entry.operations),
                        entry.summary,
                        extra,
                    ]
                )
        return len(entries)

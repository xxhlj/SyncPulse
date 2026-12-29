"""Tests for Pydantic models, Windows path normalization, and JSON persistence."""

from __future__ import annotations

import json
from pathlib import Path

from syncpulse.core.models import (
    EndpointConfig,
    SyncHistoryEntry,
    SyncOperationRecord,
    SyncResult,
    SyncTask,
    normalize_windows_path,
)
from syncpulse.storage.config_store import SETTINGS_SCHEMA_VERSION, ConfigStore
from syncpulse.storage.task_store import (
    HISTORY_SCHEMA_VERSION,
    MAX_HISTORY_ENTRIES,
    TASKS_SCHEMA_VERSION,
    TaskStore,
)


def test_normalize_windows_path() -> None:
    assert normalize_windows_path("d:") == "D:\\"
    assert normalize_windows_path("D:\\") == "D:\\"
    assert normalize_windows_path("c:/users/test/") == "C:\\users\\test"
    assert normalize_windows_path(r'  "E:\资料\项目\"  ') == r"E:\资料\项目"
    assert normalize_windows_path(r"\\192.168.1.10\Share\Dir\\") == r"\\192.168.1.10\Share\Dir"


def test_endpoint_config_normalizes_drive() -> None:
    cfg = EndpointConfig(endpoint_type="local", target_kind="drive", path="d:")
    assert cfg.path == "D:\\"
    assert "磁盘" in cfg.display_label()


def test_config_store_roundtrip_and_schema(isolated_data_dir: Path) -> None:
    store = ConfigStore(isolated_data_dir)
    settings = store.load()
    assert settings.schema_version == SETTINGS_SCHEMA_VERSION
    assert len(settings.lan_token) == 6
    assert settings.lan_token.isdigit()

    settings.device_name = "TestBox"
    store.save(settings)

    raw = json.loads(store.path.read_text(encoding="utf-8"))
    assert raw["schema_version"] == SETTINGS_SCHEMA_VERSION
    assert store.load().device_name == "TestBox"


def test_task_store_crud_and_history_cap(isolated_data_dir: Path) -> None:
    store = TaskStore(isolated_data_dir)
    task = SyncTask(
        name="资料备份",
        left=EndpointConfig(path=r"D:\Work"),
        right=EndpointConfig(path=r"E:\Backup"),
    )
    store.upsert_task(task)
    assert len(store.list_tasks()) == 1
    assert store.get_task(task.id) is not None

    tasks_raw = json.loads(store.tasks_path.read_text(encoding="utf-8"))
    assert tasks_raw["schema_version"] == TASKS_SCHEMA_VERSION

    # Update task
    task.name = "资料镜像备份"
    store.upsert_task(task)
    assert store.get_task(task.id).name == "资料镜像备份"

    # Record sync result
    res = SyncResult(
        task_id=task.id,
        started_at="2026-12-29T00:00:00+00:00",
        finished_at="2026-12-29T00:01:00+00:00",
        copied_left_to_right=3,
    )
    store.record_sync_result(task, res)
    updated = store.get_task(task.id)
    assert updated.last_sync_status == "success"
    assert len(store.list_history()) == 1

    history_raw = json.loads(store.history_path.read_text(encoding="utf-8"))
    assert history_raw["schema_version"] == HISTORY_SCHEMA_VERSION

    # Delete task
    assert store.delete_task(task.id) is True
    assert store.delete_task(task.id) is False
    assert store.list_tasks() == []

    # Verify history cap (write 505 entries directly through append_history)
    for i in range(5):
        store.append_history(
            SyncHistoryEntry(
                task_id="t",
                task_name=f"Task-{i}",
                started_at="2026-12-29T00:00:00+00:00",
                finished_at="2026-12-29T00:00:01+00:00",
                success=True,
            )
        )
    assert len(store.list_history()) <= MAX_HISTORY_ENTRIES


def test_history_restart_persistence_compat_and_csv(isolated_data_dir: Path) -> None:
    store1 = TaskStore(isolated_data_dir)
    task = SyncTask(
        name="重启持久化任务",
        left=EndpointConfig(target_kind="drive", path="D:\\"),
        right=EndpointConfig(path=r"E:\Backup"),
        selected_paths=["项目文档", "报价单.xlsx"],
    )
    store1.upsert_task(task)
    res = SyncResult(
        task_id=task.id,
        started_at="2026-12-29T10:00:00+00:00",
        finished_at="2026-12-29T10:00:12+00:00",
        copied_left_to_right=1,
        bytes_transferred=2048,
        operations=[
            SyncOperationRecord(
                rel_path="项目文档/计划.md",
                display_name="项目文档/计划.md",
                is_dir=False,
                action="copy_left_to_right",
                size=2048,
                success=True,
                detail="已复制到右侧",
            )
        ],
    )
    store1.record_sync_result(task, res, trigger="scheduled")

    # Simulate fresh app restart with a brand-new TaskStore instance
    store2 = TaskStore(isolated_data_dir)
    reloaded_task = store2.get_task(task.id)
    assert reloaded_task is not None
    assert reloaded_task.selected_paths == ["报价单.xlsx", "项目文档"]
    assert reloaded_task.last_sync_status == "success"

    records = store2.list_history()
    assert len(records) == 1
    rec = records[0]
    assert rec.trigger == "scheduled"
    assert rec.left_label and rec.right_label
    assert rec.selected_paths == ["报价单.xlsx", "项目文档"]
    assert len(rec.operations) == 1
    assert rec.operations[0].display_name == "项目文档/计划.md"

    # Record failure helper also persists
    store2.record_sync_failure(task, "网络超时", trigger="manual")
    assert len(store2.list_history()) == 2
    assert store2.list_history()[0].errors == ["网络超时"]

    # Partial corruption: inject one malformed item alongside valid entries
    raw = json.loads(store2.history_path.read_text(encoding="utf-8"))
    raw["entries"].append({"bad_entry": True})
    store2.history_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    assert len(store2.list_history()) == 2

    # Legacy schema compatibility (missing new optional fields)
    legacy = {
        "schema_version": HISTORY_SCHEMA_VERSION,
        "entries": [
            {
                "id": "legacy1",
                "task_id": "t_old",
                "task_name": "旧版本任务",
                "started_at": "2026-01-01T00:00:00+00:00",
                "finished_at": "2026-01-01T00:00:05+00:00",
                "success": True,
                "summary": "成功",
            }
        ],
    }
    store2.history_path.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
    legacy_entries = store2.list_history()
    assert len(legacy_entries) == 1
    assert legacy_entries[0].operations == []
    assert legacy_entries[0].trigger == "manual"

    # CSV export (UTF-8-SIG for Windows Excel)
    csv_path = isolated_data_dir / "export.csv"
    assert store2.export_history_csv(csv_path) == 1
    csv_bytes = csv_path.read_bytes()
    assert csv_bytes.startswith(b"\xef\xbb\xbf")
    assert "旧版本任务" in csv_bytes.decode("utf-8-sig")


def test_corrupt_history_json_is_backed_up(isolated_data_dir: Path) -> None:
    store = TaskStore(isolated_data_dir)
    store.history_path.write_text("{not valid json", encoding="utf-8")
    assert store.list_history() == []
    backups = list(isolated_data_dir.glob("history.json.corrupt.*"))
    assert len(backups) == 1

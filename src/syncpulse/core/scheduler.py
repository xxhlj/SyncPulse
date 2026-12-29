"""Background interval scheduler for tasks with ``schedule_enabled=True``."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import UTC, datetime

from syncpulse.core.models import SyncTask


class TaskScheduler:
    """Checks enabled tasks periodically and invokes ``on_trigger(task)``.

    Prevents overlapping runs of the same task id via an active-task guard set.
    """

    def __init__(
        self,
        list_tasks_fn: Callable[[], list[SyncTask]],
        on_trigger: Callable[[SyncTask], None],
        poll_interval_seconds: float = 15.0,
    ) -> None:
        self._list_tasks_fn = list_tasks_fn
        self._on_trigger = on_trigger
        self._poll_interval = poll_interval_seconds
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._running_task_ids: set[str] = set()
        self._last_triggered: dict[str, float] = {}

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop, name="SyncPulseScheduler", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def mark_task_finished(self, task_id: str) -> None:
        with self._lock:
            self._running_task_ids.discard(task_id)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            self._check_due_tasks()
            self._stop_event.wait(self._poll_interval)

    def _parse_iso_timestamp(self, value: str | None) -> float:
        if not value:
            return 0.0
        try:
            dt = datetime.fromisoformat(value)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            return dt.timestamp()
        except ValueError:
            return 0.0

    def _check_due_tasks(self) -> None:
        now = datetime.now(UTC).timestamp()
        try:
            tasks = self._list_tasks_fn()
        except Exception:
            return

        for task in tasks:
            if not task.schedule_enabled:
                continue
            interval_secs = max(60, task.schedule_interval_minutes * 60)
            last_sync_ts = self._parse_iso_timestamp(task.last_sync_at)
            with self._lock:
                if task.id in self._running_task_ids:
                    continue
                last_ref = max(last_sync_ts, self._last_triggered.get(task.id, 0.0))
                if last_ref == 0.0:
                    # Wait one full interval after scheduler starts for brand-new tasks
                    self._last_triggered[task.id] = now
                    continue
                if now - last_ref < interval_secs:
                    continue
                self._running_task_ids.add(task.id)
                self._last_triggered[task.id] = now

            try:
                self._on_trigger(task)
            except Exception:
                self.mark_task_finished(task.id)

"""Data directory resolution and atomic JSON persistence helpers."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

DATA_DIR_ENV = "SYNCPULSE_DATA_DIR"


def get_data_dir() -> Path:
    """Resolve the persistent SyncPulse data directory.

    Honors ``SYNCPULSE_DATA_DIR`` for portable mode and isolated test runs.
    Otherwise uses ``%APPDATA%\\SyncPulse`` on Windows or ``~/.syncpulse``.
    """
    override = os.environ.get(DATA_DIR_ENV, "").strip()
    if override:
        base = Path(override)
    else:
        appdata = os.environ.get("APPDATA", "").strip()
        if appdata:
            base = Path(appdata) / "SyncPulse"
        else:
            base = Path.home() / ".syncpulse"
    base.mkdir(parents=True, exist_ok=True)
    return base


def write_json_atomic(path: Path, payload: Any) -> None:
    """Write JSON atomically via sibling temp file and ``os.replace``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp.{uuid.uuid4().hex}")
    serialized = json.dumps(payload, ensure_ascii=False, indent=2)
    try:
        with tmp_path.open("w", encoding="utf-8") as fh:
            fh.write(serialized)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

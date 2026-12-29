"""Persistence for application settings (settings.json)."""

from __future__ import annotations

import json
from pathlib import Path

from syncpulse.core.models import AppSettings
from syncpulse.storage.paths import get_data_dir, write_json_atomic

SETTINGS_SCHEMA_VERSION = 1


class ConfigStore:
    """Reads and writes ``settings.json`` with schema versioning."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self._data_dir = Path(data_dir) if data_dir is not None else get_data_dir()
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._path = self._data_dir / "settings.json"

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> AppSettings:
        if not self._path.exists():
            settings = AppSettings(schema_version=SETTINGS_SCHEMA_VERSION)
            self.save(settings)
            return settings
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            settings = AppSettings.model_validate(raw)
        except Exception:
            settings = AppSettings(schema_version=SETTINGS_SCHEMA_VERSION)
            self.save(settings)
        return settings

    def save(self, settings: AppSettings) -> AppSettings:
        settings.schema_version = SETTINGS_SCHEMA_VERSION
        write_json_atomic(self._path, settings.model_dump(mode="json"))
        return settings

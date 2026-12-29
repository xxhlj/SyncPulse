"""Shared pytest fixtures for SyncPulse tests."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from syncpulse.storage.paths import DATA_DIR_ENV


@pytest.fixture
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "syncpulse_data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv(DATA_DIR_ENV, str(data_dir))
    return data_dir


@pytest.fixture
def sample_pair(tmp_path: Path) -> tuple[Path, Path]:
    """Create two directories with shared, unique, and modified files."""
    left = tmp_path / "left_dir"
    right = tmp_path / "right_dir"
    (left / "docs").mkdir(parents=True)
    (right / "docs").mkdir(parents=True)
    (left / "empty_left").mkdir()
    (right / "empty_right").mkdir()

    # Identical file
    same_l = left / "docs" / "same.txt"
    same_r = right / "docs" / "same.txt"
    same_l.write_text("identical content", encoding="utf-8")
    same_r.write_text("identical content", encoding="utf-8")
    os.utime(same_l, (1_700_000_000, 1_700_000_000))
    os.utime(same_r, (1_700_000_000, 1_700_000_000))

    # Left-only & right-only (including Chinese names)
    (left / "仅左侧文件.txt").write_text("left only data", encoding="utf-8")
    (right / "仅右侧文件.txt").write_text("right only data", encoding="utf-8")

    # Modified: left newer
    ln_l = left / "docs" / "newer_left.txt"
    ln_r = right / "docs" / "newer_left.txt"
    ln_l.write_text("new left version", encoding="utf-8")
    ln_r.write_text("old right", encoding="utf-8")
    os.utime(ln_l, (1_700_000_500, 1_700_000_500))
    os.utime(ln_r, (1_700_000_100, 1_700_000_100))

    # Modified: right newer
    rn_l = left / "docs" / "newer_right.txt"
    rn_r = right / "docs" / "newer_right.txt"
    rn_l.write_text("old left", encoding="utf-8")
    rn_r.write_text("new right version", encoding="utf-8")
    os.utime(rn_l, (1_700_000_100, 1_700_000_100))
    os.utime(rn_r, (1_700_000_600, 1_700_000_600))

    return left, right

"""Iterative local/SMB filesystem scanner, ignore matching, and SHA-256 hashing."""

from __future__ import annotations

import fnmatch
import hashlib
import os
import threading
from pathlib import Path, PurePosixPath

from syncpulse.core.models import (
    DEFAULT_DRIVE_IGNORES,
    SINGLE_FILE_KEY,
    FileEntry,
    ScanResult,
    TargetKind,
    normalize_selected_paths,
    normalize_windows_path,
)

ALWAYS_IGNORED_NAMES: tuple[str, ...] = (".syncpulse_backup", ".syncpulse_tmp_*")
HASH_CHUNK_SIZE = 1024 * 1024


class ScanCancelledError(RuntimeError):
    """Raised internally when a scan is cancelled via ``cancel_event``."""


def _effective_patterns(target_kind: TargetKind, ignore_patterns: list[str]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    sources = list(ignore_patterns) + list(ALWAYS_IGNORED_NAMES)
    if target_kind == "drive":
        sources = list(DEFAULT_DRIVE_IGNORES) + sources
    for raw in sources:
        pat = raw.strip()
        if not pat:
            continue
        key = pat.lower()
        if key not in seen:
            seen.add(key)
            merged.append(pat)
    return merged


def matches_ignore(rel_path: str, name: str, patterns: list[str]) -> bool:
    """Return True if ``name`` or ``rel_path`` matches any ignore pattern (case-insensitive)."""
    norm_rel = rel_path.replace("\\", "/").lower()
    name_l = name.lower()
    parts = [p for p in norm_rel.split("/") if p]
    for pattern in patterns:
        pat = pattern.replace("\\", "/").strip().lower()
        if not pat:
            continue
        pat_stripped = pat.strip("/")
        if "/" in pat_stripped:
            if fnmatch.fnmatchcase(norm_rel, pat_stripped) or fnmatch.fnmatchcase(
                norm_rel, f"*/{pat_stripped}"
            ):
                return True
        else:
            if fnmatch.fnmatchcase(name_l, pat_stripped):
                return True
            if any(fnmatch.fnmatchcase(part, pat_stripped) for part in parts):
                return True
    return False


def compute_file_sha256(path: Path, chunk_size: int = HASH_CHUNK_SIZE) -> str:
    """Compute SHA-256 hex digest of a file using streaming reads."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def scan_local_path(
    path: str,
    target_kind: TargetKind,
    ignore_patterns: list[str],
    compute_hash: bool = False,
    cancel_event: threading.Event | None = None,
    selected_paths: list[str] | None = None,
) -> ScanResult:
    """Scan a local or SMB drive, directory, or single file iteratively."""
    normalized = normalize_windows_path(path)
    root = Path(normalized)
    warnings: list[str] = []

    if target_kind == "file":
        if cancel_event is not None and cancel_event.is_set():
            raise ScanCancelledError("扫描已取消")
        if not root.exists():
            return ScanResult(
                entries={},
                warnings=[],
                root_exists=False,
                target_kind="file",
                root_name=root.name or normalized,
            )
        if root.is_dir():
            return ScanResult(
                entries={},
                warnings=[f"路径是目录而非文件: {normalized}"],
                root_exists=True,
                target_kind="file",
                root_name=root.name or normalized,
            )
        try:
            stat = root.stat()
            sha256 = compute_file_sha256(root) if compute_hash else None
            entry = FileEntry(
                rel_path=SINGLE_FILE_KEY,
                is_dir=False,
                size=stat.st_size,
                mtime=stat.st_mtime,
                sha256=sha256,
            )
            return ScanResult(
                entries={SINGLE_FILE_KEY: entry},
                warnings=[],
                root_exists=True,
                target_kind="file",
                root_name=root.name or normalized,
            )
        except OSError as exc:
            return ScanResult(
                entries={},
                warnings=[f"无法读取文件 {normalized}: {exc}"],
                root_exists=False,
                target_kind="file",
                root_name=root.name or normalized,
            )

    if not root.exists():
        return ScanResult(
            entries={},
            warnings=[],
            root_exists=False,
            target_kind=target_kind,
            root_name=root.name or normalized,
        )

    patterns = _effective_patterns(target_kind, ignore_patterns)
    entries: dict[str, FileEntry] = {}
    stack: list[tuple[Path, str]] = []

    if selected_paths:
        normalized_selected = normalize_selected_paths(selected_paths)
        for rel_item in normalized_selected:
            if cancel_event is not None and cancel_event.is_set():
                raise ScanCancelledError("扫描已取消")
            item_path = root.joinpath(*PurePosixPath(rel_item).parts)
            if not item_path.exists():
                continue
            if matches_ignore(rel_item, item_path.name, patterns):
                continue
            try:
                if item_path.is_symlink():
                    continue
                is_dir = item_path.is_dir()
                stat = item_path.stat()
            except (PermissionError, OSError) as exc:
                warnings.append(f"跳过无权限/异常项 {rel_item}: {exc}")
                continue
            if is_dir:
                entries[rel_item] = FileEntry(
                    rel_path=rel_item,
                    is_dir=True,
                    size=0,
                    mtime=stat.st_mtime,
                    sha256=None,
                )
                stack.append((item_path, rel_item))
            else:
                sha256: str | None = None
                if compute_hash:
                    try:
                        sha256 = compute_file_sha256(item_path)
                    except (PermissionError, OSError) as exc:
                        warnings.append(f"计算哈希失败 {rel_item}: {exc}")
                        continue
                entries[rel_item] = FileEntry(
                    rel_path=rel_item,
                    is_dir=False,
                    size=stat.st_size,
                    mtime=stat.st_mtime,
                    sha256=sha256,
                )
    else:
        stack.append((root, ""))

    while stack:
        if cancel_event is not None and cancel_event.is_set():
            raise ScanCancelledError("扫描已取消")
        current_dir, rel_prefix = stack.pop()
        try:
            with os.scandir(current_dir) as it:
                for dir_entry in it:
                    if cancel_event is not None and cancel_event.is_set():
                        raise ScanCancelledError("扫描已取消")
                    name = dir_entry.name
                    rel_path = f"{rel_prefix}/{name}" if rel_prefix else name

                    if matches_ignore(rel_path, name, patterns):
                        continue

                    try:
                        if dir_entry.is_symlink():
                            continue
                        is_dir = dir_entry.is_dir(follow_symlinks=False)
                        stat = dir_entry.stat(follow_symlinks=False)
                    except (PermissionError, OSError) as exc:
                        warnings.append(f"跳过无权限/异常项 {rel_path}: {exc}")
                        continue

                    if is_dir:
                        entries[rel_path] = FileEntry(
                            rel_path=rel_path,
                            is_dir=True,
                            size=0,
                            mtime=stat.st_mtime,
                            sha256=None,
                        )
                        stack.append((Path(dir_entry.path), rel_path))
                    else:
                        sha256: str | None = None
                        if compute_hash:
                            try:
                                sha256 = compute_file_sha256(Path(dir_entry.path))
                            except (PermissionError, OSError) as exc:
                                warnings.append(f"计算哈希失败 {rel_path}: {exc}")
                                continue
                        entries[rel_path] = FileEntry(
                            rel_path=rel_path,
                            is_dir=False,
                            size=stat.st_size,
                            mtime=stat.st_mtime,
                            sha256=sha256,
                        )
        except (PermissionError, OSError) as exc:
            label = rel_prefix or str(current_dir)
            warnings.append(f"无法访问目录 {label}: {exc}")

    return ScanResult(
        entries=entries,
        warnings=warnings,
        root_exists=True,
        target_kind=target_kind,
        root_name=root.name or normalized,
    )

"""Pydantic v2 domain models, enums, and path normalization helpers."""

from __future__ import annotations

import re
import secrets
import socket
import uuid
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

SINGLE_FILE_KEY = "__SINGLE_FILE__"
MAX_RECORDED_OPERATIONS = 2000

DEFAULT_IGNORE_PATTERNS: list[str] = [
    ".syncpulse_backup",
    ".syncpulse_tmp_*",
    "Thumbs.db",
    "desktop.ini",
    ".DS_Store",
]

DEFAULT_DRIVE_IGNORES: list[str] = [
    "$RECYCLE.BIN",
    "System Volume Information",
    "Recovery",
    "Config.Msi",
    "MSOCache",
    "pagefile.sys",
    "hiberfil.sys",
    "swapfile.sys",
    "DumpStack.log.tmp",
    ".syncpulse_backup",
    ".syncpulse_tmp_*",
]

EndpointType = Literal["local", "lan"]
TargetKind = Literal["drive", "directory", "file"]
SyncStrategy = Literal[
    "mirror_left",
    "mirror_right",
    "backup_left_to_right",
    "backup_right_to_left",
    "bidirectional_merge",
]
StrategyChoice = Literal[
    "mirror_left",
    "mirror_right",
    "backup_left_to_right",
    "backup_right_to_left",
    "bidirectional_merge",
    "skip_all",
]
DeletePolicy = Literal["trash", "backup", "permanent"]
CompareMode = Literal["smart", "hash", "size_mtime"]
DiffStatus = Literal[
    "left_only",
    "right_only",
    "modified_left_newer",
    "modified_right_newer",
    "modified_conflict",
    "moved",
    "identical",
]
DiffAction = Literal[
    "copy_left_to_right",
    "copy_right_to_left",
    "delete_right",
    "delete_left",
    "move_right_to_left_path",
    "move_left_to_right_path",
    "skip",
]
MovedHint = Literal["", "left_moved", "right_moved", "unknown"]


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def generate_pin() -> str:
    """Generate a random 6-digit numeric pairing PIN."""
    return f"{secrets.randbelow(1_000_000):06d}"


def normalize_windows_path(raw_path: str) -> str:
    """Normalize Windows drive, directory, file, and UNC/SMB paths safely.

    Converts bare drive letters such as ``"d:"`` into ``"D:\\"`` so
    ``pathlib.Path`` always treats them as the drive root instead of a relative
    working directory path.
    """
    cleaned = raw_path.strip().strip('"').strip("'").strip()
    if not cleaned:
        return ""

    if re.fullmatch(r"[A-Za-z]:", cleaned):
        return f"{cleaned[0].upper()}:\\"

    if cleaned.startswith("\\\\") or cleaned.startswith("//"):
        rest = cleaned[2:].replace("/", "\\")
        rest = re.sub(r"\\+", r"\\", rest).rstrip("\\")
        return f"\\\\{rest}" if rest else "\\\\"

    if re.match(r"^[A-Za-z]:[/\\]", cleaned):
        drive = cleaned[0].upper()
        rest = cleaned[2:].replace("/", "\\")
        rest = re.sub(r"\\+", r"\\", rest)
        if rest == "\\":
            return f"{drive}:\\"
        return f"{drive}:{rest.rstrip('\\')}"

    return cleaned


def normalize_selected_paths(paths: list[str]) -> list[str]:
    """Normalize, validate, deduplicate, and collapse selective sync paths.

    Each entry is normalized to a POSIX relative path without leading/trailing
    slashes. Entries containing ``..``, absolute prefixes, or Windows drive
    letters are silently dropped for safety. If both a parent directory and a
    descendant are present, only the parent directory is retained.
    """
    cleaned: list[str] = []
    seen_lower: set[str] = set()
    for raw in paths:
        if not isinstance(raw, str):
            continue
        text = raw.strip().replace("\\", "/")
        if not text or text.startswith("/") or text == SINGLE_FILE_KEY:
            continue
        # Reject drive-letter absolute paths such as "D:/foo" or "C:"
        if re.match(r"^[A-Za-z]:", text):
            continue
        parts = [p for p in text.split("/") if p and p != "."]
        if not parts or any(p == ".." for p in parts):
            continue
        norm = "/".join(parts)
        key = norm.lower()
        if key in seen_lower:
            continue
        seen_lower.add(key)
        cleaned.append(norm)

    # Sort shorter (ancestor) paths first and collapse redundant descendants
    cleaned.sort(key=lambda p: (p.count("/"), p.lower()))
    collapsed: list[str] = []
    collapsed_lower: list[str] = []
    for item in cleaned:
        item_l = item.lower()
        if any(item_l == parent or item_l.startswith(f"{parent}/") for parent in collapsed_lower):
            continue
        collapsed.append(item)
        collapsed_lower.append(item_l)
    return collapsed


class EndpointConfig(BaseModel):
    """Configuration for one side (left or right) of a sync task."""

    endpoint_type: EndpointType = "local"
    target_kind: TargetKind = "directory"
    path: str = ""
    peer_host: str = ""
    peer_port: int = Field(default=18765, ge=1, le=65535)
    peer_token: str = ""
    peer_name: str = ""

    @field_validator("path")
    @classmethod
    def _validate_path(cls, value: str) -> str:
        return normalize_windows_path(value)

    @field_validator("peer_host", "peer_token", "peer_name")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return value.strip()

    def is_smb(self) -> bool:
        return self.endpoint_type == "local" and self.path.startswith("\\\\")

    def display_label(self) -> str:
        kind_map = {"drive": "磁盘", "directory": "目录", "file": "文件"}
        kind_text = kind_map.get(self.target_kind, self.target_kind)
        if self.endpoint_type == "lan":
            peer_tag = self.peer_name or f"{self.peer_host}:{self.peer_port}"
            return f"[局域网·{kind_text}] {peer_tag} · {self.path}"
        if self.is_smb():
            return f"[SMB共享·{kind_text}] {self.path}"
        return f"[本机·{kind_text}] {self.path}"


class SyncTask(BaseModel):
    """A user-configured synchronization task shown on the home page."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    name: str
    left: EndpointConfig
    right: EndpointConfig
    default_strategy: SyncStrategy = "mirror_left"
    delete_policy: DeletePolicy = "trash"
    compare_mode: CompareMode = "smart"
    ignore_patterns: list[str] = Field(default_factory=lambda: list(DEFAULT_IGNORE_PATTERNS))
    selected_paths: list[str] = Field(default_factory=list)
    schedule_enabled: bool = False
    schedule_interval_minutes: int = Field(default=60, ge=1, le=10080)
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    last_sync_at: str | None = None
    last_sync_status: str = ""
    last_sync_summary: str = ""

    @field_validator("selected_paths")
    @classmethod
    def _validate_selected_paths(cls, value: list[str]) -> list[str]:
        return normalize_selected_paths(value)


class FileEntry(BaseModel):
    """Metadata of a single scanned file or directory."""

    rel_path: str
    is_dir: bool = False
    size: int = 0
    mtime: float = 0.0
    sha256: str | None = None


class ScanResult(BaseModel):
    """Snapshot produced by scanning an endpoint."""

    entries: dict[str, FileEntry] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    root_exists: bool = True
    target_kind: TargetKind = "directory"
    root_name: str = ""


class DiffItem(BaseModel):
    """Single item in a left-vs-right comparison result."""

    rel_path: str
    display_name: str
    is_dir: bool = False
    status: DiffStatus
    left_entry: FileEntry | None = None
    right_entry: FileEntry | None = None
    action: DiffAction = "skip"
    reason: str = ""
    left_rel_path: str = ""
    right_rel_path: str = ""
    moved_hint: MovedHint = ""
    sha256: str = ""


class SyncProgress(BaseModel):
    """Live progress payload emitted during scan or sync execution."""

    phase: str
    current_index: int = 0
    total_items: int = 0
    current_path: str = ""
    bytes_done: int = 0
    bytes_total: int = 0


class SyncOperationRecord(BaseModel):
    """Per-file or per-directory action captured in a persisted sync record."""

    rel_path: str
    display_name: str
    is_dir: bool = False
    action: DiffAction
    size: int = 0
    success: bool = True
    detail: str = ""


class SyncResult(BaseModel):
    """Outcome summary returned after executing a sync plan."""

    task_id: str
    started_at: str
    finished_at: str
    success: bool = True
    cancelled: bool = False
    copied_left_to_right: int = 0
    copied_right_to_left: int = 0
    deleted_left: int = 0
    deleted_right: int = 0
    moved_left: int = 0
    moved_right: int = 0
    skipped: int = 0
    bytes_transferred: int = 0
    errors: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    operations: list[SyncOperationRecord] = Field(default_factory=list)
    operations_truncated: bool = False

    def summary_text(self) -> str:
        if self.cancelled:
            status = "已取消"
        elif self.errors:
            status = f"部分失败({len(self.errors)}个错误)"
        else:
            status = "成功"
        text = (
            f"{status} · 左→右 {self.copied_left_to_right} / "
            f"右→左 {self.copied_right_to_left} / "
            f"删除左 {self.deleted_left} / 删除右 {self.deleted_right}"
        )
        if self.moved_left or self.moved_right:
            text += f" / 移动左 {self.moved_left} / 移动右 {self.moved_right}"
        return text


class SyncHistoryEntry(BaseModel):
    """Persisted record of a completed sync execution."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    task_id: str
    task_name: str
    started_at: str
    finished_at: str
    success: bool
    cancelled: bool = False
    copied_left_to_right: int = 0
    copied_right_to_left: int = 0
    deleted_left: int = 0
    deleted_right: int = 0
    moved_left: int = 0
    moved_right: int = 0
    skipped: int = 0
    bytes_transferred: int = 0
    summary: str = ""
    errors: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    left_label: str = ""
    right_label: str = ""
    selected_paths: list[str] = Field(default_factory=list)
    trigger: Literal["manual", "scheduled"] = "manual"
    operations: list[SyncOperationRecord] = Field(default_factory=list)
    operations_truncated: bool = False


class AppSettings(BaseModel):
    """Application settings persisted in settings.json."""

    schema_version: int = 1
    device_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    device_name: str = Field(default_factory=socket.gethostname)
    lan_enabled: bool = True
    lan_port: int = Field(default=18765, ge=1024, le=65535)
    discovery_port: int = Field(default=18766, ge=1024, le=65535)
    lan_token: str = Field(default_factory=generate_pin)
    default_delete_policy: DeletePolicy = "trash"


class PeerInfo(BaseModel):
    """Discovered LAN peer running SyncPulse."""

    device_id: str
    device_name: str
    host: str
    port: int
    protocol_version: str = "1"
    last_seen: float = 0.0

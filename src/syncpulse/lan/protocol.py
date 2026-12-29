"""Protocol constants and request/response schemas for SyncPulse LAN API v1."""

from __future__ import annotations

from pydantic import BaseModel, Field

from syncpulse.core.models import DeletePolicy, TargetKind

PROTOCOL_VERSION = "1"
API_PREFIX = "/api/v1"
TOKEN_HEADER = "X-SyncPulse-Token"
DISCOVERY_MAGIC = "SYNCPULSE_DISCOVER_V1"
DISCOVERY_INTERVAL_SECONDS = 3.0
PEER_TTL_SECONDS = 15.0


class HealthResponse(BaseModel):
    ok: bool = True
    device_id: str
    device_name: str
    protocol_version: str = PROTOCOL_VERSION


class ScanRequest(BaseModel):
    path: str
    target_kind: TargetKind = "directory"
    ignore_patterns: list[str] = Field(default_factory=list)
    compute_hash: bool = False
    selected_paths: list[str] = Field(default_factory=list)


class MkdirRequest(BaseModel):
    root: str
    target_kind: TargetKind = "directory"
    rel_path: str


class DeleteRequest(BaseModel):
    root: str
    target_kind: TargetKind = "directory"
    rel_path: str
    is_dir: bool = False
    policy: DeletePolicy = "trash"


class DeleteResponse(BaseModel):
    ok: bool = True
    note: str | None = None


class MoveRequest(BaseModel):
    root: str
    target_kind: TargetKind = "directory"
    src_rel_path: str
    dst_rel_path: str

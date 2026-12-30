"""SyncEndpoint abstraction with LocalEndpoint (local/SMB) and LanPeerEndpoint."""

from __future__ import annotations

import ctypes
import os
import shutil
import stat
import string
import sys
import threading
import uuid
from abc import ABC, abstractmethod
from collections.abc import Iterable, Iterator
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

import httpx
from send2trash import send2trash

from syncpulse.core.models import (
    SINGLE_FILE_KEY,
    DeletePolicy,
    EndpointConfig,
    ScanResult,
    TargetKind,
    normalize_windows_path,
)
from syncpulse.core.scanner import compute_file_sha256, scan_local_path

DEFAULT_CHUNK_SIZE = 1024 * 1024
TOKEN_HEADER = "X-SyncPulse-Token"


def resolve_local_target(root_path: str, target_kind: TargetKind, rel_path: str) -> Path:
    """Safely resolve a relative sync key to a concrete local/SMB Path.

    Rejects any path traversal attempt (``..``) or absolute paths in ``rel_path``.
    """
    norm_root = normalize_windows_path(root_path)
    root = Path(norm_root)
    if target_kind == "file" or rel_path == SINGLE_FILE_KEY:
        return root

    clean_rel = rel_path.replace("\\", "/").lstrip("/")
    if not clean_rel:
        return root

    posix = PurePosixPath(clean_rel)
    if posix.is_absolute() or ".." in posix.parts:
        raise ValueError(f"非法的相对路径: {rel_path}")

    return root.joinpath(*posix.parts)


def list_local_drives() -> list[dict[str, Any]]:
    """Return available local drives with capacity details."""
    drives: list[dict[str, Any]] = []
    if sys.platform == "win32":
        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        for idx, letter in enumerate(string.ascii_uppercase):
            if not (bitmask & (1 << idx)):
                continue
            drive_path = f"{letter}:\\"
            total = 0
            free = 0
            try:
                usage = shutil.disk_usage(drive_path)
                total = usage.total
                free = usage.free
            except OSError:
                pass
            drives.append(
                {
                    "path": drive_path,
                    "name": f"本地磁盘 ({letter}:)",
                    "total_bytes": total,
                    "free_bytes": free,
                }
            )
    else:
        usage = shutil.disk_usage("/")
        drives.append(
            {
                "path": "/",
                "name": "根目录 (/)",
                "total_bytes": usage.total,
                "free_bytes": usage.free,
            }
        )
    return drives


def list_local_children(path: str) -> list[dict[str, Any]]:
    """List direct child files and directories of a local/SMB directory."""
    target = Path(normalize_windows_path(path))
    if not target.exists():
        raise FileNotFoundError(f"路径不存在: {path}")
    if not target.is_dir():
        raise NotADirectoryError(f"不是目录: {path}")

    items: list[dict[str, Any]] = []
    with os.scandir(target) as it:
        for entry in it:
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                stat = entry.stat(follow_symlinks=False)
                size = 0 if is_dir else stat.st_size
                mtime = stat.st_mtime
            except OSError:
                continue
            items.append(
                {
                    "name": entry.name,
                    "full_path": entry.path,
                    "is_dir": is_dir,
                    "size": size,
                    "mtime": mtime,
                }
            )
    items.sort(key=lambda item: (not item["is_dir"], item["name"].lower()))
    return items


def move_local_entry(
    root_path: str,
    target_kind: TargetKind,
    src_rel_path: str,
    dst_rel_path: str,
) -> None:
    """Safely move/rename a local or SMB file in place without overwriting distinct files.

    Handles Windows case-only renames (e.g. ``A.txt`` -> ``a.txt``) via a two-step
    sibling temporary rename. Rejects path traversal, empty/single-file targets,
    missing sources, directory sources, and collisions with distinct files.
    """
    if target_kind == "file":
        raise ValueError("单文件模式不支持原地移动")
    if not src_rel_path or not dst_rel_path:
        raise ValueError("源路径和目标路径不能为空")
    if src_rel_path == SINGLE_FILE_KEY or dst_rel_path == SINGLE_FILE_KEY:
        raise ValueError("单文件键不支持原地移动")

    src = resolve_local_target(root_path, target_kind, src_rel_path)
    dst = resolve_local_target(root_path, target_kind, dst_rel_path)

    if not src.exists():
        raise FileNotFoundError(f"源文件不存在: {src_rel_path}")
    if src.is_dir():
        raise ValueError(f"不支持原地移动目录: {src_rel_path}")

    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        same_file = False
        try:
            same_file = os.path.samefile(src, dst)
        except OSError:
            same_file = False
        if not same_file:
            raise FileExistsError(f"目标路径已存在其他文件，拒绝覆盖: {dst_rel_path}")
        # Case-only rename on Windows NTFS/FAT32: go through a sibling temp name
        tmp_name = src.with_name(f".syncpulse_tmp_{uuid.uuid4().hex}")
        os.rename(src, tmp_name)
        try:
            os.rename(tmp_name, dst)
        except Exception:
            try:
                os.rename(tmp_name, src)
            except OSError:
                pass
            raise
        return

    shutil.move(str(src), str(dst))


def delete_local_entry(
    root_path: str,
    target_kind: TargetKind,
    rel_path: str,
    is_dir: bool,
    policy: DeletePolicy,
) -> str | None:
    """Delete a local/SMB entry respecting ``DeletePolicy`` safely.

    Returns an optional human-readable note (for example, when UNC paths or
    unsupported volumes automatically fall back from Recycle Bin to backup).
    """
    target = resolve_local_target(root_path, target_kind, rel_path)
    if not target.exists() and not target.is_symlink():
        return None

    norm_root = normalize_windows_path(root_path)
    is_unc = norm_root.startswith("\\\\")

    def _move_to_backup(note_prefix: str = "") -> str:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        if target_kind == "file" or rel_path == SINGLE_FILE_KEY:
            backup_base = target.parent / ".syncpulse_backup" / stamp
            dest = backup_base / target.name
        else:
            backup_base = Path(norm_root) / ".syncpulse_backup" / stamp
            posix_parts = PurePosixPath(rel_path.replace("\\", "/")).parts
            dest = backup_base.joinpath(*posix_parts)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(target), str(dest))
        msg = f"已备份到 {dest}"
        return f"{note_prefix}{msg}" if note_prefix else msg

    if policy == "trash":
        if is_unc:
            return _move_to_backup("UNC 共享路径不支持回收站，")
        try:
            send2trash(str(target))
            return None
        except Exception as exc:
            return _move_to_backup(f"回收站不可用({exc})，已回退备份：")

    if policy == "backup":
        return _move_to_backup()

    # Permanent delete (clear Windows read-only attribute automatically on PermissionError)
    def _on_rmtree_exc(func, path_str, _exc):
        try:
            os.chmod(path_str, stat.S_IWRITE)
            func(path_str)
        except OSError:
            raise

    if is_dir and target.is_dir():
        shutil.rmtree(target, onexc=_on_rmtree_exc)
    else:
        try:
            target.unlink()
        except PermissionError:
            os.chmod(target, stat.S_IWRITE)
            target.unlink()
    return None


class SyncEndpoint(ABC):
    """Unified interface for local drives/dirs/files, SMB shares, and LAN peers."""

    def __init__(self, config: EndpointConfig) -> None:
        self.config = config

    @abstractmethod
    def scan(
        self,
        ignore_patterns: list[str],
        compute_hash: bool = False,
        cancel_event: threading.Event | None = None,
        selected_paths: list[str] | None = None,
    ) -> ScanResult: ...

    @abstractmethod
    def get_file_hash(self, rel_path: str) -> str: ...

    @abstractmethod
    def read_chunks(
        self, rel_path: str, chunk_size: int = DEFAULT_CHUNK_SIZE
    ) -> Iterator[bytes]: ...

    @abstractmethod
    def write_chunks(
        self, rel_path: str, chunks: Iterable[bytes], mtime: float | None = None
    ) -> int: ...

    @abstractmethod
    def ensure_dir(self, rel_path: str) -> None: ...

    @abstractmethod
    def delete_entry(self, rel_path: str, is_dir: bool, policy: DeletePolicy) -> str | None: ...

    @abstractmethod
    def move_entry(self, src_rel_path: str, dst_rel_path: str) -> None: ...

    @abstractmethod
    def list_drives(self) -> list[dict[str, Any]]: ...

    @abstractmethod
    def list_children(self, path: str) -> list[dict[str, Any]]: ...

    @abstractmethod
    def test_connection(self) -> tuple[bool, str]: ...

    def close(self) -> None:  # noqa: B027
        """Release underlying resources if any."""


class LocalEndpoint(SyncEndpoint):
    """Endpoint backed by local filesystem drives, directories, files, or SMB shares."""

    def _target(self, rel_path: str) -> Path:
        return resolve_local_target(self.config.path, self.config.target_kind, rel_path)

    def scan(
        self,
        ignore_patterns: list[str],
        compute_hash: bool = False,
        cancel_event: threading.Event | None = None,
        selected_paths: list[str] | None = None,
    ) -> ScanResult:
        return scan_local_path(
            path=self.config.path,
            target_kind=self.config.target_kind,
            ignore_patterns=ignore_patterns,
            compute_hash=compute_hash,
            cancel_event=cancel_event,
            selected_paths=selected_paths,
        )

    def get_file_hash(self, rel_path: str) -> str:
        return compute_file_sha256(self._target(rel_path))

    def read_chunks(
        self, rel_path: str, chunk_size: int = DEFAULT_CHUNK_SIZE
    ) -> Iterator[bytes]:
        target = self._target(rel_path)
        with target.open("rb") as fh:
            while True:
                chunk = fh.read(chunk_size)
                if not chunk:
                    break
                yield chunk

    def write_chunks(
        self, rel_path: str, chunks: Iterable[bytes], mtime: float | None = None
    ) -> int:
        dest = self._target(rel_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = dest.with_name(f".syncpulse_tmp_{uuid.uuid4().hex}")
        written = 0
        try:
            with tmp_path.open("wb") as fh:
                for chunk in chunks:
                    if not chunk:
                        continue
                    fh.write(chunk)
                    written += len(chunk)
                fh.flush()
            os.replace(tmp_path, dest)
            if mtime is not None:
                try:
                    os.utime(dest, (mtime, mtime))
                except OSError:
                    pass
            return written
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    def ensure_dir(self, rel_path: str) -> None:
        if self.config.target_kind == "file" or rel_path == SINGLE_FILE_KEY:
            self._target(rel_path).parent.mkdir(parents=True, exist_ok=True)
            return
        self._target(rel_path).mkdir(parents=True, exist_ok=True)

    def delete_entry(self, rel_path: str, is_dir: bool, policy: DeletePolicy) -> str | None:
        return delete_local_entry(
            root_path=self.config.path,
            target_kind=self.config.target_kind,
            rel_path=rel_path,
            is_dir=is_dir,
            policy=policy,
        )

    def move_entry(self, src_rel_path: str, dst_rel_path: str) -> None:
        move_local_entry(
            root_path=self.config.path,
            target_kind=self.config.target_kind,
            src_rel_path=src_rel_path,
            dst_rel_path=dst_rel_path,
        )

    def list_drives(self) -> list[dict[str, Any]]:
        return list_local_drives()

    def list_children(self, path: str) -> list[dict[str, Any]]:
        return list_local_children(path)

    def test_connection(self) -> tuple[bool, str]:
        if not self.config.path:
            return False, "路径为空"
        path = Path(normalize_windows_path(self.config.path))
        if path.exists():
            return True, f"路径可访问: {path}"
        if self.config.target_kind == "file" and path.parent.exists():
            return True, f"目标文件尚未创建，所在目录可访问: {path.parent}"
        return False, f"路径不存在或无法访问: {path}"


class LanPeerEndpoint(SyncEndpoint):
    """Endpoint communicating with a remote SyncPulse peer over HTTP `/api/v1`.

    Uses a thread-local ``httpx.Client`` per worker thread so concurrent file
    transfers never share mutable connection pool state across threads.
    """

    def __init__(self, config: EndpointConfig, timeout: float = 120.0) -> None:
        super().__init__(config)
        self._base_url = f"http://{config.peer_host}:{config.peer_port}/api/v1"
        self._headers = {TOKEN_HEADER: config.peer_token}
        self._timeout = httpx.Timeout(timeout, connect=10.0)
        self._tls = threading.local()
        self._clients_lock = threading.Lock()
        self._all_clients: list[httpx.Client] = []

    @property
    def _client(self) -> httpx.Client:
        client: httpx.Client | None = getattr(self._tls, "client", None)
        if client is None or client.is_closed:
            client = httpx.Client(
                base_url=self._base_url,
                headers=self._headers,
                timeout=self._timeout,
                limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
            )
            self._tls.client = client
            with self._clients_lock:
                self._all_clients.append(client)
        return client

    def close(self) -> None:
        with self._clients_lock:
            clients = list(self._all_clients)
            self._all_clients.clear()
        for client in clients:
            try:
                client.close()
            except Exception:
                pass

    def _raise_for_status(self, resp: httpx.Response) -> None:
        if resp.status_code == 401:
            raise PermissionError("局域网配对码（PIN）错误或未授权")
        if resp.status_code >= 400:
            detail = ""
            try:
                body = resp.json()
                detail = str(body.get("detail", ""))
            except Exception:
                detail = resp.text
            raise RuntimeError(f"对端返回错误 ({resp.status_code}): {detail}")

    def scan(
        self,
        ignore_patterns: list[str],
        compute_hash: bool = False,
        cancel_event: threading.Event | None = None,
        selected_paths: list[str] | None = None,
    ) -> ScanResult:
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("扫描已取消")
        resp = self._client.post(
            "/scan",
            json={
                "path": self.config.path,
                "target_kind": self.config.target_kind,
                "ignore_patterns": ignore_patterns,
                "compute_hash": compute_hash,
                "selected_paths": list(selected_paths or []),
            },
        )
        self._raise_for_status(resp)
        return ScanResult.model_validate(resp.json())

    def get_file_hash(self, rel_path: str) -> str:
        resp = self._client.get(
            "/hash",
            params={
                "root": self.config.path,
                "target_kind": self.config.target_kind,
                "rel_path": rel_path,
            },
        )
        self._raise_for_status(resp)
        return str(resp.json()["sha256"])

    def read_chunks(
        self, rel_path: str, chunk_size: int = DEFAULT_CHUNK_SIZE
    ) -> Iterator[bytes]:
        with self._client.stream(
            "GET",
            "/file",
            params={
                "root": self.config.path,
                "target_kind": self.config.target_kind,
                "rel_path": rel_path,
            },
        ) as resp:
            if resp.status_code >= 400:
                resp.read()
                self._raise_for_status(resp)
            yield from resp.iter_bytes(chunk_size=chunk_size)

    def write_chunks(
        self, rel_path: str, chunks: Iterable[bytes], mtime: float | None = None
    ) -> int:
        total = 0

        def _counting_stream() -> Iterator[bytes]:
            nonlocal total
            for chunk in chunks:
                if not chunk:
                    continue
                total += len(chunk)
                yield chunk

        params: dict[str, Any] = {
            "root": self.config.path,
            "target_kind": self.config.target_kind,
            "rel_path": rel_path,
        }
        if mtime is not None:
            params["mtime"] = str(mtime)

        resp = self._client.put(
            "/file",
            params=params,
            content=_counting_stream(),
            headers={"Content-Type": "application/octet-stream"},
        )
        self._raise_for_status(resp)
        data = resp.json()
        return int(data.get("bytes_written", total))

    def ensure_dir(self, rel_path: str) -> None:
        resp = self._client.post(
            "/mkdir",
            json={
                "root": self.config.path,
                "target_kind": self.config.target_kind,
                "rel_path": rel_path,
            },
        )
        self._raise_for_status(resp)

    def delete_entry(self, rel_path: str, is_dir: bool, policy: DeletePolicy) -> str | None:
        resp = self._client.post(
            "/delete",
            json={
                "root": self.config.path,
                "target_kind": self.config.target_kind,
                "rel_path": rel_path,
                "is_dir": is_dir,
                "policy": policy,
            },
        )
        self._raise_for_status(resp)
        note = resp.json().get("note")
        return str(note) if note else None

    def move_entry(self, src_rel_path: str, dst_rel_path: str) -> None:
        resp = self._client.post(
            "/move",
            json={
                "root": self.config.path,
                "target_kind": self.config.target_kind,
                "src_rel_path": src_rel_path,
                "dst_rel_path": dst_rel_path,
            },
        )
        if resp.status_code in (404, 405):
            detail = ""
            try:
                detail = str(resp.json().get("detail", ""))
            except Exception:
                detail = resp.text
            if resp.status_code == 405 or "Not Found" in detail:
                raise NotImplementedError("对端版本不支持原地移动接口 /api/v1/move")
        self._raise_for_status(resp)

    def list_drives(self) -> list[dict[str, Any]]:
        resp = self._client.get("/drives")
        self._raise_for_status(resp)
        return list(resp.json().get("drives", []))

    def list_children(self, path: str) -> list[dict[str, Any]]:
        resp = self._client.get("/browse", params={"path": path})
        self._raise_for_status(resp)
        return list(resp.json().get("items", []))

    def test_connection(self) -> tuple[bool, str]:
        try:
            resp = self._client.get("/health")
            if resp.status_code == 401:
                return False, "配对码（PIN）不正确"
            self._raise_for_status(resp)
            info = resp.json()
            name = info.get("device_name", self.config.peer_host)
            return True, f"连接成功：{name} (v{info.get('protocol_version', '?')})"
        except httpx.HTTPError as exc:
            return False, f"无法连接对端：{exc}"
        except Exception as exc:
            return False, f"连接失败：{exc}"


def create_endpoint(config: EndpointConfig) -> SyncEndpoint:
    """Factory returning the appropriate ``SyncEndpoint`` implementation."""
    if config.endpoint_type == "lan":
        return LanPeerEndpoint(config)
    return LocalEndpoint(config)

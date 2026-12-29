"""FastAPI + Uvicorn LAN peer server for SyncPulse."""

from __future__ import annotations

import hmac
import logging
import os
import socket
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Annotated, Any

import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from syncpulse.core.endpoints import (
    DEFAULT_CHUNK_SIZE,
    delete_local_entry,
    list_local_children,
    list_local_drives,
    move_local_entry,
    resolve_local_target,
)
from syncpulse.core.models import SINGLE_FILE_KEY, TargetKind
from syncpulse.core.scanner import compute_file_sha256, scan_local_path
from syncpulse.lan.protocol import (
    API_PREFIX,
    PROTOCOL_VERSION,
    TOKEN_HEADER,
    DeleteRequest,
    DeleteResponse,
    HealthResponse,
    MkdirRequest,
    MoveRequest,
    ScanRequest,
)

logger = logging.getLogger(__name__)


def get_local_ips() -> list[str]:
    """Return non-loopback IPv4 addresses of this machine for LAN pairing."""
    ips: set[str] = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                ips.add(ip)
    except OSError:
        pass
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127."):
                ips.add(ip)
    except OSError:
        pass
    return sorted(ips) or ["127.0.0.1"]


def _resolve_or_400(root: str, target_kind: TargetKind, rel_path: str) -> Path:
    try:
        return resolve_local_target(root, target_kind, rel_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def create_lan_app(
    get_token_fn: Callable[[], str],
    get_device_info_fn: Callable[[], tuple[str, str]],
) -> FastAPI:
    """Create the FastAPI app implementing SyncPulse LAN protocol v1."""
    app = FastAPI(title="SyncPulse LAN API", version=PROTOCOL_VERSION)

    def require_token(
        request: Request,
        token: str | None = Header(default=None, alias=TOKEN_HEADER),
    ) -> None:
        expected = get_token_fn()
        if not token or not expected or not hmac.compare_digest(token, expected):
            client_ip = request.client.host if request.client else "unknown"
            logger.warning("局域网鉴权失败：来自 %s 的配对码无效", client_ip)
            raise HTTPException(status_code=401, detail="配对码（PIN）无效")

    @app.get(f"{API_PREFIX}/health", response_model=HealthResponse)
    def health(_: None = Depends(require_token)) -> HealthResponse:
        device_id, device_name = get_device_info_fn()
        return HealthResponse(
            ok=True,
            device_id=device_id,
            device_name=device_name,
            protocol_version=PROTOCOL_VERSION,
        )

    @app.get(f"{API_PREFIX}/drives")
    def drives(_: None = Depends(require_token)) -> dict[str, Any]:
        return {"drives": list_local_drives()}

    @app.get(f"{API_PREFIX}/browse")
    def browse(
        path: str = Query(..., description="UTF-8 directory path on this peer"),
        _: None = Depends(require_token),
    ) -> dict[str, Any]:
        try:
            items = list_local_children(path)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except NotADirectoryError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {"items": items}

    @app.post(f"{API_PREFIX}/scan")
    def scan(
        req: ScanRequest,
        _: None = Depends(require_token),
    ) -> dict[str, Any]:
        result = scan_local_path(
            path=req.path,
            target_kind=req.target_kind,
            ignore_patterns=req.ignore_patterns,
            compute_hash=req.compute_hash,
            selected_paths=req.selected_paths or None,
        )
        return result.model_dump(mode="json")

    @app.get(f"{API_PREFIX}/hash")
    def file_hash(
        root: str = Query(...),
        target_kind: Annotated[TargetKind, Query()] = "directory",
        rel_path: str = Query(...),
        _: None = Depends(require_token),
    ) -> dict[str, str]:
        target = _resolve_or_400(root, target_kind, rel_path)
        if not target.exists() or target.is_dir():
            raise HTTPException(status_code=404, detail=f"文件不存在: {rel_path}")
        try:
            digest = compute_file_sha256(target)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {"sha256": digest}

    @app.get(f"{API_PREFIX}/file")
    def download_file(
        root: str = Query(...),
        target_kind: Annotated[TargetKind, Query()] = "directory",
        rel_path: str = Query(...),
        _: None = Depends(require_token),
    ) -> StreamingResponse:
        target = _resolve_or_400(root, target_kind, rel_path)
        if not target.exists() or target.is_dir():
            raise HTTPException(status_code=404, detail=f"文件不存在: {rel_path}")

        def _iter_file() -> Iterator[bytes]:
            with target.open("rb") as fh:
                while True:
                    chunk = fh.read(DEFAULT_CHUNK_SIZE)
                    if not chunk:
                        break
                    yield chunk

        return StreamingResponse(_iter_file(), media_type="application/octet-stream")

    @app.put(f"{API_PREFIX}/file")
    async def upload_file(
        request: Request,
        root: str = Query(...),
        target_kind: Annotated[TargetKind, Query()] = "directory",
        rel_path: str = Query(...),
        mtime: float | None = Query(default=None),
        _: None = Depends(require_token),
    ) -> dict[str, Any]:
        dest = _resolve_or_400(root, target_kind, rel_path)
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

        tmp_path = dest.with_name(f".syncpulse_tmp_{uuid.uuid4().hex}")
        written = 0
        try:
            with tmp_path.open("wb") as fh:
                async for chunk in request.stream():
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
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

        return {"ok": True, "bytes_written": written}

    @app.post(f"{API_PREFIX}/mkdir")
    def mkdir(
        req: MkdirRequest,
        _: None = Depends(require_token),
    ) -> dict[str, bool]:
        target = _resolve_or_400(req.root, req.target_kind, req.rel_path)
        try:
            if req.target_kind == "file" or req.rel_path == SINGLE_FILE_KEY:
                target.parent.mkdir(parents=True, exist_ok=True)
            else:
                target.mkdir(parents=True, exist_ok=True)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {"ok": True}

    @app.post(f"{API_PREFIX}/delete", response_model=DeleteResponse)
    def delete(
        req: DeleteRequest,
        _: None = Depends(require_token),
    ) -> DeleteResponse:
        _resolve_or_400(req.root, req.target_kind, req.rel_path)
        try:
            note = delete_local_entry(
                root_path=req.root,
                target_kind=req.target_kind,
                rel_path=req.rel_path,
                is_dir=req.is_dir,
                policy=req.policy,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return DeleteResponse(ok=True, note=note)

    @app.post(f"{API_PREFIX}/move")
    def move(
        req: MoveRequest,
        _: None = Depends(require_token),
    ) -> dict[str, bool]:
        _resolve_or_400(req.root, req.target_kind, req.src_rel_path)
        _resolve_or_400(req.root, req.target_kind, req.dst_rel_path)
        try:
            move_local_entry(
                root_path=req.root,
                target_kind=req.target_kind,
                src_rel_path=req.src_rel_path,
                dst_rel_path=req.dst_rel_path,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {"ok": True}

    return app


class LanServer:
    """Runs the SyncPulse FastAPI app via Uvicorn in a background daemon thread."""

    def __init__(
        self,
        get_token_fn: Callable[[], str],
        get_device_info_fn: Callable[[], tuple[str, str]],
        bind_host: str = "0.0.0.0",
        port: int = 18765,
    ) -> None:
        self._get_token_fn = get_token_fn
        self._get_device_info_fn = get_device_info_fn
        self.bind_host = bind_host
        self.requested_port = port
        self.actual_port: int = port
        self.last_error: str = ""
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        return (
            self._server is not None
            and self._server.started
            and self._thread is not None
            and self._thread.is_alive()
        )

    def start(self, wait_timeout: float = 5.0) -> bool:
        if self.is_running:
            return True
        self.last_error = ""
        app = create_lan_app(self._get_token_fn, self._get_device_info_fn)
        config = uvicorn.Config(
            app=app,
            host=self.bind_host,
            port=self.requested_port,
            log_level="warning",
            access_log=False,
            log_config=None,
            timeout_keep_alive=30,
        )
        server = uvicorn.Server(config)
        self._server = server

        def _serve() -> None:
            try:
                server.run()
            except Exception as exc:
                self.last_error = str(exc)
                logger.exception("局域网 HTTP 服务异常退出: %s", exc)

        thread = threading.Thread(target=_serve, name="SyncPulseLanServer", daemon=True)
        self._thread = thread
        thread.start()

        deadline = time.monotonic() + wait_timeout
        while time.monotonic() < deadline:
            if server.started:
                for srv in getattr(server, "servers", []) or []:
                    for sock in getattr(srv, "sockets", []) or []:
                        addr = sock.getsockname()
                        if addr and len(addr) >= 2:
                            self.actual_port = int(addr[1])
                            break
                logger.info("局域网 HTTP 服务已启动：%s:%d", self.bind_host, self.actual_port)
                return True
            if not thread.is_alive():
                logger.error("局域网 HTTP 服务启动失败：%s", self.last_error or "线程提前退出")
                return False
            time.sleep(0.05)
        if not server.started:
            logger.error("局域网 HTTP 服务启动超时（%s:%d）", self.bind_host, self.requested_port)
        return server.started

    def stop(self, timeout: float = 3.0) -> None:
        was_running = self._server is not None
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=timeout)
        self._server = None
        self._thread = None
        if was_running:
            logger.info("局域网 HTTP 服务已停止")

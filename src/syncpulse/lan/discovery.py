"""UDP broadcast peer auto-discovery (never broadcasts PIN/token)."""

from __future__ import annotations

import json
import logging
import socket
import threading
import time

from syncpulse.core.models import PeerInfo
from syncpulse.lan.protocol import (
    DISCOVERY_INTERVAL_SECONDS,
    DISCOVERY_MAGIC,
    PEER_TTL_SECONDS,
    PROTOCOL_VERSION,
)

logger = logging.getLogger(__name__)


class LanDiscovery:
    """Broadcasts presence beacons and tracks other SyncPulse LAN peers."""

    def __init__(
        self,
        device_id: str,
        device_name: str,
        service_port: int,
        discovery_port: int = 18766,
    ) -> None:
        self.device_id = device_id
        self.device_name = device_name
        self.service_port = service_port
        self.discovery_port = discovery_port
        self.last_error: str = ""

        self._lock = threading.Lock()
        self._peers: dict[str, PeerInfo] = {}
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._sock: socket.socket | None = None

    def update_identity(self, device_name: str, service_port: int) -> None:
        self.device_name = device_name
        self.service_port = service_port

    def start(self) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return True
        self.last_error = ""
        self._stop_event.clear()
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.settimeout(0.5)
            sock.bind(("", self.discovery_port))
            self._sock = sock
        except OSError as exc:
            self.last_error = f"UDP 自动发现端口 {self.discovery_port} 监听失败: {exc}"
            logger.error("%s", self.last_error)
            self._sock = None
            return False

        self._thread = threading.Thread(
            target=self._run_loop, name="SyncPulseLanDiscovery", daemon=True
        )
        self._thread.start()
        logger.info("UDP 自动发现已启动：端口 %d", self.discovery_port)
        return True

    def stop(self, timeout: float = 2.0) -> None:
        was_running = self._thread is not None or self._sock is not None
        self._stop_event.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None
        if was_running:
            logger.info("UDP 自动发现已停止")

    def get_peers(self) -> list[PeerInfo]:
        now = time.monotonic()
        with self._lock:
            expired = [
                pid
                for pid, peer in self._peers.items()
                if now - peer.last_seen > PEER_TTL_SECONDS
            ]
            for pid in expired:
                self._peers.pop(pid, None)
            return sorted(self._peers.values(), key=lambda p: (p.device_name.lower(), p.host))

    def send_beacon_now(self) -> None:
        sock = self._sock
        if sock is None:
            return
        payload = {
            "magic": DISCOVERY_MAGIC,
            "device_id": self.device_id,
            "device_name": self.device_name,
            "port": self.service_port,
            "protocol_version": PROTOCOL_VERSION,
        }
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            sock.sendto(data, ("255.255.255.255", self.discovery_port))
        except OSError:
            pass

    def _run_loop(self) -> None:
        next_beacon = 0.0
        while not self._stop_event.is_set():
            now = time.monotonic()
            if now >= next_beacon:
                self.send_beacon_now()
                next_beacon = now + DISCOVERY_INTERVAL_SECONDS

            sock = self._sock
            if sock is None:
                break
            try:
                raw, addr = sock.recvfrom(4096)
            except TimeoutError:
                continue
            except OSError:
                break

            try:
                msg = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue

            if not isinstance(msg, dict) or msg.get("magic") != DISCOVERY_MAGIC:
                continue
            peer_id = str(msg.get("device_id", "")).strip()
            if not peer_id or peer_id == self.device_id:
                continue
            try:
                peer_port = int(msg.get("port", 18765))
            except (TypeError, ValueError):
                continue
            peer_name = str(msg.get("device_name", addr[0])).strip() or addr[0]
            proto = str(msg.get("protocol_version", "1"))
            info = PeerInfo(
                device_id=peer_id,
                device_name=peer_name,
                host=addr[0],
                port=peer_port,
                protocol_version=proto,
                last_seen=time.monotonic(),
            )
            with self._lock:
                self._peers[peer_id] = info

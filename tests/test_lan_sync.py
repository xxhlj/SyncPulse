"""Loopback integration tests for LanServer + LanPeerEndpoint."""

from __future__ import annotations

import os
from pathlib import Path

from syncpulse.core.diff_engine import compare_endpoints
from syncpulse.core.endpoints import LanPeerEndpoint, LocalEndpoint
from syncpulse.core.executor import execute_diff_items
from syncpulse.core.models import EndpointConfig, SyncTask
from syncpulse.lan.server import LanServer


def test_lan_loopback_auth_transfer_and_zero_diff(tmp_path: Path) -> None:
    local_dir = tmp_path / "local_side"
    remote_dir = tmp_path / "remote_side"
    (local_dir / "子目录").mkdir(parents=True)
    remote_dir.mkdir(parents=True)

    src_file = local_dir / "子目录" / "中文文件.txt"
    src_file.write_text("局域网 UTF-8 传输测试内容", encoding="utf-8")
    target_mtime = 1_700_123_456.0
    os.utime(src_file, (target_mtime, target_mtime))

    remote_only = remote_dir / "远程独有.txt"
    remote_only.write_text("来自远程设备", encoding="utf-8")

    token = "654321"
    server = LanServer(
        get_token_fn=lambda: token,
        get_device_info_fn=lambda: ("peer-1", "TestPeerPC"),
        bind_host="127.0.0.1",
        port=0,
    )
    assert server.start(wait_timeout=5.0) is True
    port = server.actual_port

    try:
        # Wrong PIN must fail
        bad_ep = LanPeerEndpoint(
            EndpointConfig(
                endpoint_type="lan",
                path=str(remote_dir),
                peer_host="127.0.0.1",
                peer_port=port,
                peer_token="000000",
            )
        )
        ok, msg = bad_ep.test_connection()
        bad_ep.close()
        assert ok is False
        assert "PIN" in msg or "配对码" in msg

        # Valid LAN endpoint
        lan_cfg = EndpointConfig(
            endpoint_type="lan",
            target_kind="directory",
            path=str(remote_dir),
            peer_host="127.0.0.1",
            peer_port=port,
            peer_token=token,
        )
        right_ep = LanPeerEndpoint(lan_cfg)
        left_ep = LocalEndpoint(EndpointConfig(path=str(local_dir)))

        try:
            ok, msg = right_ep.test_connection()
            assert ok is True
            assert "TestPeerPC" in msg

            drives = right_ep.list_drives()
            assert len(drives) >= 1

            children = right_ep.list_children(str(remote_dir))
            assert any(item["name"] == "远程独有.txt" for item in children)

            task = SyncTask(
                name="LAN Bidirectional",
                left=left_ep.config,
                right=lan_cfg,
                default_strategy="bidirectional_merge",
                delete_policy="backup",
            )
            items, warnings = compare_endpoints(
                left_ep, right_ep, task.ignore_patterns, strategy="bidirectional_merge"
            )
            assert warnings == []

            result = execute_diff_items(task, left_ep, right_ep, items)
            assert result.success is True
            assert result.errors == []

            uploaded = remote_dir / "子目录" / "中文文件.txt"
            downloaded = local_dir / "远程独有.txt"
            assert uploaded.read_text(encoding="utf-8") == "局域网 UTF-8 传输测试内容"
            assert abs(uploaded.stat().st_mtime - target_mtime) <= 2.0
            assert downloaded.read_text(encoding="utf-8") == "来自远程设备"

            # Re-scan must yield zero differences
            after_items, _ = compare_endpoints(
                left_ep, right_ep, task.ignore_patterns, strategy="bidirectional_merge"
            )
            assert all(item.status == "identical" for item in after_items)

            # Safe delete over LAN using backup policy
            note = right_ep.delete_entry("子目录/中文文件.txt", False, "backup")
            assert not uploaded.exists()
            assert note is not None and "已备份" in note

            # Selective sync over LAN leaves unchecked folders untouched
            (local_dir / "选中目录").mkdir()
            (local_dir / "未选目录").mkdir()
            (local_dir / "选中目录" / "in.txt").write_text("only this", encoding="utf-8")
            (local_dir / "未选目录" / "out.txt").write_text("skip this", encoding="utf-8")
            (remote_dir / "远程保留未选").mkdir()
            (remote_dir / "远程保留未选" / "keep.txt").write_text("keep", encoding="utf-8")

            sel_task = SyncTask(
                name="LAN Selective",
                left=left_ep.config,
                right=lan_cfg,
                default_strategy="mirror_left",
                delete_policy="permanent",
                selected_paths=["选中目录"],
            )
            sel_items, _ = compare_endpoints(
                left_ep,
                right_ep,
                sel_task.ignore_patterns,
                strategy="mirror_left",
                selected_paths=sel_task.selected_paths,
            )
            sel_res = execute_diff_items(sel_task, left_ep, right_ep, sel_items)
            assert sel_res.success is True
            assert (remote_dir / "选中目录" / "in.txt").read_text(encoding="utf-8") == "only this"
            assert not (remote_dir / "未选目录").exists()
            assert (remote_dir / "远程保留未选" / "keep.txt").read_text(encoding="utf-8") == "keep"

            # Zero-retransfer LAN move via POST /api/v1/move + security checks
            import httpx

            moved_payload = b"large-lan-moved-content-" * 300
            (local_dir / "新位置").mkdir()
            (local_dir / "新位置" / "视频素材.dat").write_bytes(moved_payload)
            (remote_dir / "旧位置").mkdir()
            (remote_dir / "旧位置" / "视频素材.dat").write_bytes(moved_payload)
            (remote_dir / "占用.dat").write_bytes(b"do-not-overwrite")

            # Wrong PIN -> 401
            r401 = httpx.post(
                f"http://127.0.0.1:{port}/api/v1/move",
                headers={"X-SyncPulse-Token": "000000"},
                json={
                    "root": str(remote_dir),
                    "target_kind": "directory",
                    "src_rel_path": "旧位置/视频素材.dat",
                    "dst_rel_path": "新位置/视频素材.dat",
                },
            )
            assert r401.status_code == 401

            # Path traversal -> 400
            r400 = httpx.post(
                f"http://127.0.0.1:{port}/api/v1/move",
                headers={"X-SyncPulse-Token": token},
                json={
                    "root": str(remote_dir),
                    "target_kind": "directory",
                    "src_rel_path": "旧位置/视频素材.dat",
                    "dst_rel_path": "../escape.dat",
                },
            )
            assert r400.status_code == 400

            # Destination collision -> 409
            r409 = httpx.post(
                f"http://127.0.0.1:{port}/api/v1/move",
                headers={"X-SyncPulse-Token": token},
                json={
                    "root": str(remote_dir),
                    "target_kind": "directory",
                    "src_rel_path": "旧位置/视频素材.dat",
                    "dst_rel_path": "占用.dat",
                },
            )
            assert r409.status_code == 409

            # Valid move via compare_endpoints + execute_diff_items: 0 bytes transferred!
            mv_task = SyncTask(
                name="LAN Move Zero Retransfer",
                left=left_ep.config,
                right=lan_cfg,
                default_strategy="mirror_left",
                selected_paths=["新位置/视频素材.dat", "旧位置/视频素材.dat"],
            )
            mv_items, _ = compare_endpoints(
                left_ep,
                right_ep,
                mv_task.ignore_patterns,
                strategy="mirror_left",
                selected_paths=mv_task.selected_paths,
            )
            assert any(i.status == "moved" for i in mv_items)
            mv_res = execute_diff_items(mv_task, left_ep, right_ep, mv_items)
            assert mv_res.success is True
            assert mv_res.moved_right == 1
            assert mv_res.bytes_transferred == 0
            assert (remote_dir / "新位置" / "视频素材.dat").read_bytes() == moved_payload
            assert not (remote_dir / "旧位置" / "视频素材.dat").exists()
        finally:
            right_ep.close()
    finally:
        server.stop()

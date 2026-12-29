"""Render real SyncPulse PySide6 screens to docs/screenshots/ for visual QA and docs."""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from syncpulse.core.diff_engine import compare_endpoints
from syncpulse.core.endpoints import LocalEndpoint
from syncpulse.core.models import (
    EndpointConfig,
    PeerInfo,
    SyncHistoryEntry,
    SyncOperationRecord,
    SyncTask,
)
from syncpulse.storage.config_store import ConfigStore
from syncpulse.storage.runtime_log import close_runtime_logging, setup_runtime_logging
from syncpulse.storage.task_store import TaskStore
from syncpulse.ui.dialogs.diff_sync_dialog import DiffSyncDialog
from syncpulse.ui.dialogs.task_editor import TaskEditorDialog
from syncpulse.ui.main_window import MainWindow
from syncpulse.ui.theme import APP_STYLESHEET
from syncpulse.ui.widgets.move_resolution_dialog import MoveResolutionDialog
from syncpulse.ui.widgets.selective_tree_dialog import SelectiveTreeDialog
from syncpulse.ui.widgets.sync_record_dialog import SyncRecordDetailDialog


def _ensure_cjk_font(app: QApplication) -> None:
    """Load Windows Microsoft YaHei font explicitly when running offscreen."""
    candidates = [
        Path(r"C:\Windows\Fonts\msyh.ttc"),
        Path(r"C:\Windows\Fonts\msyh.ttf"),
        Path(r"C:\Windows\Fonts\simhei.ttf"),
        Path(r"C:\Windows\Fonts\simsun.ttc"),
    ]
    for font_path in candidates:
        if font_path.exists():
            font_id = QFontDatabase.addApplicationFont(str(font_path))
            if font_id >= 0:
                families = QFontDatabase.applicationFontFamilies(font_id)
                if families:
                    app.setFont(QFont(families[0], 10))
                    return


def _pump(app: QApplication, rounds: int = 4) -> None:
    for _ in range(rounds):
        app.processEvents()


def main() -> int:
    repo_root = Path(__file__).resolve().parents[1]
    out_dir = repo_root / "docs" / "screenshots"
    out_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="syncpulse_shots_") as tmp:
        tmp_path = Path(tmp)
        data_dir = tmp_path / "data"
        left_dir = tmp_path / "工作资料"
        right_dir = tmp_path / "备份盘"
        (left_dir / "项目文档").mkdir(parents=True)
        (right_dir / "项目文档").mkdir(parents=True)

        same_l = left_dir / "项目文档" / "架构说明.md"
        same_r = right_dir / "项目文档" / "架构说明.md"
        same_l.write_text("# SyncPulse Architecture", encoding="utf-8")
        same_r.write_text("# SyncPulse Architecture", encoding="utf-8")
        os.utime(same_l, (1_700_000_000, 1_700_000_000))
        os.utime(same_r, (1_700_000_000, 1_700_000_000))

        (left_dir / "仅左侧新增_报价单.xlsx").write_bytes(b"a" * 24_500)
        (right_dir / "仅右侧旧文件.txt").write_bytes(b"b" * 1_800)

        nl_l = left_dir / "项目文档" / "开发进度.md"
        nl_r = right_dir / "项目文档" / "开发进度.md"
        nl_l.write_bytes(b"new left content " * 800)
        nl_r.write_bytes(b"old right content" * 200)
        os.utime(nl_l, (1_700_010_000, 1_700_010_000))
        os.utime(nl_r, (1_700_001_000, 1_700_001_000))

        nr_l = left_dir / "项目文档" / "会议纪要.docx"
        nr_r = right_dir / "项目文档" / "会议纪要.docx"
        nr_l.write_bytes(b"old" * 300)
        nr_r.write_bytes(b"newer right" * 1_500)
        os.utime(nr_l, (1_700_002_000, 1_700_002_000))
        os.utime(nr_r, (1_700_020_000, 1_700_020_000))

        # Moved content-identical file (different location on left vs right)
        mv_data = b"identical large project deck " * 800
        (left_dir / "项目文档" / "2026定稿").mkdir(parents=True)
        (right_dir / "临时目录").mkdir(parents=True)
        (left_dir / "项目文档" / "2026定稿" / "汇报PPT.pptx").write_bytes(mv_data)
        (right_dir / "临时目录" / "汇报PPT.pptx").write_bytes(mv_data)

        os.environ["SYNCPULSE_DATA_DIR"] = str(data_dir)
        config_store = ConfigStore(data_dir)
        task_store = TaskStore(data_dir)

        settings = config_store.load()
        settings.device_name = "DEV-WORKSTATION"
        settings.lan_token = "482913"
        config_store.save(settings)

        task_local = SyncTask(
            name="本机 D盘工作资料 → 移动硬盘备份",
            left=EndpointConfig(endpoint_type="local", target_kind="directory", path=str(left_dir)),
            right=EndpointConfig(endpoint_type="local", target_kind="directory", path=str(right_dir)),
            default_strategy="backup_left_to_right",
            schedule_enabled=True,
            schedule_interval_minutes=60,
            last_sync_at="2026-12-29T09:10:00+00:00",
            last_sync_status="success",
            last_sync_summary="成功 · 左→右 12 / 右→左 0 / 删除左 0 / 删除右 1",
        )
        task_lan = SyncTask(
            name="办公室主机 ←→ 家庭笔记本 双向同步",
            left=EndpointConfig(endpoint_type="local", target_kind="drive", path="D:\\"),
            right=EndpointConfig(
                endpoint_type="lan",
                target_kind="directory",
                path=r"E:\SyncData",
                peer_host="192.168.1.25",
                peer_port=18765,
                peer_token="654321",
                peer_name="HOME-LAPTOP",
            ),
            default_strategy="bidirectional_merge",
            selected_paths=["项目文档", "报价单.xlsx"],
            schedule_enabled=False,
            last_sync_status="",
        )
        task_mirror = SyncTask(
            name="E盘个人学习 → U盘镜像对齐",
            left=EndpointConfig(endpoint_type="local", target_kind="drive", path="E:\\"),
            right=EndpointConfig(
                endpoint_type="local",
                target_kind="directory",
                path=r"U:\备份\Thinkbook\E盘-个人资料",
            ),
            default_strategy="mirror_left",
            selected_paths=["学习资料", "笔记"],
            schedule_enabled=False,
            last_sync_status="success",
            last_sync_summary="成功 · 左→右 45 / 右→左 0 / 删除左 0 / 删除右 2",
        )
        task_store.upsert_task(task_local)
        task_store.upsert_task(task_lan)
        task_store.upsert_task(task_mirror)

        sample_record = SyncHistoryEntry(
            task_id=task_local.id,
            task_name=task_local.name,
            started_at="2026-12-29T09:09:42+00:00",
            finished_at="2026-12-29T09:10:00+00:00",
            success=True,
            copied_left_to_right=3,
            deleted_right=1,
            skipped=2,
            bytes_transferred=39_800,
            summary="成功 · 左→右 3 / 右→左 0 / 删除左 0 / 删除右 1",
            left_label=task_local.left.display_label(),
            right_label=task_local.right.display_label(),
            selected_paths=["项目文档", "报价单.xlsx"],
            trigger="manual",
            operations=[
                SyncOperationRecord(
                    rel_path="项目文档/开发进度.md",
                    display_name="项目文档/开发进度.md",
                    action="copy_left_to_right",
                    size=13_600,
                    success=True,
                    detail="已复制到右侧",
                ),
                SyncOperationRecord(
                    rel_path="仅左侧新增_报价单.xlsx",
                    display_name="仅左侧新增_报价单.xlsx",
                    action="copy_left_to_right",
                    size=24_500,
                    success=True,
                    detail="已复制到右侧",
                ),
                SyncOperationRecord(
                    rel_path="仅右侧旧文件.txt",
                    display_name="仅右侧旧文件.txt",
                    action="delete_right",
                    size=1_800,
                    success=True,
                    detail="已移动到回收站",
                ),
            ],
        )
        sample_fail = SyncHistoryEntry(
            task_id=task_lan.id,
            task_name=task_lan.name,
            started_at="2026-12-29T08:00:00+00:00",
            finished_at="2026-12-29T08:00:04+00:00",
            success=False,
            summary="部分失败(1个错误) · 左→右 0 / 右→左 0 / 删除左 0 / 删除右 0",
            left_label=task_lan.left.display_label(),
            right_label=task_lan.right.display_label(),
            selected_paths=["项目文档", "报价单.xlsx"],
            trigger="scheduled",
            errors=["无法连接对端 192.168.1.25:18765（连接超时）"],
        )
        task_store.append_history(sample_fail)
        task_store.append_history(sample_record)

        app = QApplication.instance() or QApplication(sys.argv)
        _ensure_cjk_font(app)
        app.setStyleSheet(APP_STYLESHEET)

        win = MainWindow(config_store=config_store, task_store=task_store, start_services=False)
        win.resize(1180, 760)
        win.show()
        _pump(app)

        # 1. Home tasks page
        shot1 = out_dir / "01_home_tasks.png"
        assert win.grab().save(str(shot1)), f"Failed to save {shot1}"

        # 2. Task editor dialog
        editor = TaskEditorDialog(task=task_lan, discovery=win.discovery, parent=win)
        editor.resize(960, 740)
        editor.show()
        _pump(app)
        shot2 = out_dir / "02_task_editor.png"
        assert editor.grab().save(str(shot2)), f"Failed to save {shot2}"
        editor.close()

        # 5. Dual-pane selective checkable tree + target directory picker dialog
        (left_dir / "照片素材").mkdir()
        (left_dir / "照片素材" / "封面.png").write_bytes(b"p" * 4096)
        (left_dir / "软件安装包").mkdir()
        (left_dir / "软件安装包" / "setup.exe").write_bytes(b"e" * 8192)
        (right_dir / "E盘资料备份").mkdir()
        (right_dir / "照片归档").mkdir()
        (right_dir / "项目备份").mkdir()
        sel_dlg = SelectiveTreeDialog(
            left_cfg=task_local.left,
            right_cfg=task_local.right,
            initial_selected=["项目文档/开发进度.md", "照片素材"],
            strategy="backup_left_to_right",
            parent=win,
        )
        if sel_dlg.target_pane is not None:
            sel_dlg.target_pane.select_path(str(right_dir / "E盘资料备份"))
        sel_dlg.resize(1080, 640)
        sel_dlg.show()
        _pump(app)
        shot5 = out_dir / "05_selective_tree.png"
        assert sel_dlg.grab().save(str(shot5)), f"Failed to save {shot5}"
        sel_dlg.close()

        # 3. Diff workbench dialog
        left_ep = LocalEndpoint(task_local.left)
        right_ep = LocalEndpoint(task_local.right)
        items, warnings = compare_endpoints(
            left_ep,
            right_ep,
            task_local.ignore_patterns,
            compare_mode="smart",
            strategy="bidirectional_merge",
            baseline_paths={"临时目录/汇报PPT.pptx"},
        )
        diff_dlg = DiffSyncDialog(
            task=task_local,
            task_store=task_store,
            auto_scan=False,
            prompt_on_moves=False,
            parent=win,
        )
        diff_dlg.resize(1120, 720)
        diff_dlg.load_items_for_test(items, warnings)
        diff_dlg.show()
        _pump(app)
        shot3 = out_dir / "03_diff_workbench.png"
        assert diff_dlg.grab().save(str(shot3)), f"Failed to save {shot3}"
        diff_dlg.close()

        # 8. Move resolution dialog
        moved_items = [i for i in items if i.status == "moved"]
        mv_dlg = MoveResolutionDialog(
            moved_items=moved_items,
            left_label=task_local.left.display_label(),
            right_label=task_local.right.display_label(),
            parent=win,
        )
        mv_dlg.resize(1020, 500)
        mv_dlg.show()
        _pump(app)
        shot8 = out_dir / "08_move_resolution.png"
        assert mv_dlg.grab().save(str(shot8)), f"Failed to save {shot8}"
        mv_dlg.close()

        # 4. LAN devices page (populate one sample discovered peer directly in table)
        win.switch_page(1)
        win.discovery._peers["sample-peer"] = PeerInfo(
            device_id="sample-peer",
            device_name="HOME-LAPTOP",
            host="192.168.1.25",
            port=18765,
            protocol_version="1",
            last_seen=time.monotonic(),
        )
        win.refresh_peers_table()
        _pump(app)
        shot4 = out_dir / "04_lan_devices.png"
        assert win.grab().save(str(shot4)), f"Failed to save {shot4}"

        # 6. Sync records page
        win.switch_page(2)
        _pump(app)
        shot6 = out_dir / "06_sync_records.png"
        assert win.grab().save(str(shot6)), f"Failed to save {shot6}"

        # 9. Runtime log page (showing INFO / WARNING / ERROR + traceback highlight)
        import logging

        setup_runtime_logging(data_dir)
        demo_logger = logging.getLogger("syncpulse.demo")
        demo_logger.info("局域网 HTTP 服务已启动：0.0.0.0:18765")
        demo_logger.info("开始扫描对比 | 模式=size_mtime | 策略=mirror_left | 局部勾选=2 项")
        demo_logger.warning("传输中断，准备重试 (1/2) 项目文档/汇报PPT.pptx: ConnectionResetError")
        try:
            raise OSError("[WinError 32] 另一个程序正在使用此文件，进程无法访问。")
        except OSError:
            demo_logger.error("复制左→右失败 项目文档/锁定文件.xlsx", exc_info=True)
        win.switch_page(3)
        _pump(app)
        shot9 = out_dir / "09_runtime_log.png"
        assert win.grab().save(str(shot9)), f"Failed to save {shot9}"

        # 7. Sync record detail dialog
        detail_dlg = SyncRecordDetailDialog(sample_record, parent=win)
        detail_dlg.resize(940, 620)
        detail_dlg.show()
        _pump(app)
        shot7 = out_dir / "07_record_detail.png"
        assert detail_dlg.grab().save(str(shot7)), f"Failed to save {shot7}"
        detail_dlg.close()

        win.close()
        close_runtime_logging()

    for name in (
        "01_home_tasks.png",
        "02_task_editor.png",
        "03_diff_workbench.png",
        "04_lan_devices.png",
        "05_selective_tree.png",
        "06_sync_records.png",
        "07_record_detail.png",
        "08_move_resolution.png",
        "09_runtime_log.png",
    ):
        p = out_dir / name
        print(f"SAVED: {p} ({p.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

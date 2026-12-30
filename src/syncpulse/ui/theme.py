"""Modern light-slate QSS theme and human-readable formatting helpers."""

from __future__ import annotations

from datetime import datetime

APP_STYLESHEET = """
QWidget {
    font-family: "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", sans-serif;
    font-size: 13px;
    color: #1E293B;
}

QMainWindow, QDialog {
    background-color: #F1F5F9;
}

QFrame#Sidebar {
    background-color: #0F172A;
    border: none;
}

QLabel#BrandTitle {
    color: #F8FAFC;
    font-size: 20px;
    font-weight: 700;
}

QLabel#BrandSubtitle {
    color: #94A3B8;
    font-size: 11px;
}

QPushButton#NavButton {
    background-color: transparent;
    color: #CBD5E1;
    border: none;
    border-radius: 8px;
    padding: 10px 14px;
    text-align: left;
    font-size: 13px;
    font-weight: 500;
}

QPushButton#NavButton:hover {
    background-color: #1E293B;
    color: #F8FAFC;
}

QPushButton#NavButton[active="true"] {
    background-color: #2563EB;
    color: #FFFFFF;
    font-weight: 600;
}

QLabel#PageTitle {
    font-size: 20px;
    font-weight: 700;
    color: #0F172A;
}

QLabel#PageSubtitle {
    font-size: 12px;
    color: #64748B;
}

QFrame#Card {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 12px;
}

QFrame#Card:hover {
    border: 1px solid #CBD5E1;
}

QFrame#SubCard {
    background-color: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-radius: 10px;
}

QFrame#WarningBanner {
    background-color: #FFFBEB;
    border: 1px solid #FDE68A;
    border-radius: 8px;
}

QLabel#BadgeBlue {
    background-color: #DBEAFE;
    color: #1D4ED8;
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}

QLabel#BadgeGreen {
    background-color: #DCFCE7;
    color: #15803D;
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}

QLabel#BadgeAmber {
    background-color: #FEF3C7;
    color: #B45309;
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}

QLabel#BadgeRed {
    background-color: #FEE2E2;
    color: #B91C1C;
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}

QLabel#BadgeSlate {
    background-color: #E2E8F0;
    color: #475569;
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}

QPushButton {
    background-color: #FFFFFF;
    color: #1E293B;
    border: 1px solid #CBD5E1;
    border-radius: 7px;
    padding: 6px 14px;
    font-weight: 500;
}

QPushButton:hover {
    background-color: #F8FAFC;
    border-color: #94A3B8;
}

QPushButton:disabled {
    background-color: #F1F5F9;
    color: #94A3B8;
    border-color: #E2E8F0;
}

QPushButton#PrimaryButton {
    background-color: #2563EB;
    color: #FFFFFF;
    border: 1px solid #2563EB;
    font-weight: 600;
}

QPushButton#PrimaryButton:hover {
    background-color: #1D4ED8;
    border-color: #1D4ED8;
}

QPushButton#PrimaryButton:disabled {
    background-color: #93C5FD;
    border-color: #93C5FD;
}

QPushButton#SuccessButton {
    background-color: #16A34A;
    color: #FFFFFF;
    border: 1px solid #16A34A;
    font-weight: 600;
}

QPushButton#SuccessButton:hover {
    background-color: #15803D;
    border-color: #15803D;
}

QPushButton#DangerButton {
    background-color: #FFFFFF;
    color: #DC2626;
    border: 1px solid #FCA5A5;
}

QPushButton#DangerButton:hover {
    background-color: #FEF2F2;
    border-color: #DC2626;
}

QLineEdit, QPlainTextEdit, QComboBox, QSpinBox {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 7px;
    padding: 5px 9px;
    color: #0F172A;
    selection-background-color: #BFDBFE;
}

QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus {
    border: 1px solid #2563EB;
}

QComboBox::drop-down {
    border: none;
    width: 22px;
}

QGroupBox {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 10px;
    margin-top: 12px;
    padding-top: 14px;
    font-weight: 600;
    color: #0F172A;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
}

QTableWidget {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 8px;
    gridline-color: #F1F5F9;
    selection-background-color: #EFF6FF;
    selection-color: #0F172A;
}

QHeaderView::section {
    background-color: #F8FAFC;
    color: #475569;
    font-weight: 600;
    padding: 7px 8px;
    border: none;
    border-bottom: 1px solid #E2E8F0;
}

QProgressBar {
    background-color: #E2E8F0;
    border: none;
    border-radius: 6px;
    height: 12px;
    text-align: center;
    font-size: 10px;
    color: #0F172A;
}

QProgressBar::chunk {
    background-color: #2563EB;
    border-radius: 6px;
}

QScrollArea {
    border: none;
    background-color: transparent;
}

QWidget#TasksContainer {
    background-color: transparent;
}

QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px;
}

QScrollBar::handle:vertical {
    background: #CBD5E1;
    border-radius: 4px;
    min-height: 24px;
}

QScrollBar::handle:vertical:hover {
    background: #94A3B8;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}

QFrame#TreeContainer {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 8px;
}

QFrame#TreeSelectAllBar {
    background-color: #F8FAFC;
    border: none;
    border-bottom: 1px solid #E2E8F0;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
}

QFrame#TreeContainer QTreeWidget {
    background-color: #FFFFFF;
    border: none;
    border-bottom-left-radius: 7px;
    border-bottom-right-radius: 7px;
    outline: none;
    selection-background-color: #EFF6FF;
    selection-color: #0F172A;
}

QFrame#TreeContainer QTreeWidget::item {
    padding: 3px 2px;
}

QFrame#TreeContainer QTreeWidget::item:hover {
    background-color: #F8FAFC;
}

QFrame#TreeContainer QTreeWidget::item:selected {
    background-color: #DBEAFE;
    color: #0F172A;
}

QCheckBox#SelectAllCheckBox {
    font-weight: 600;
    color: #0F172A;
    spacing: 8px;
}
"""


def format_bytes(size: int | float) -> str:
    """Format byte counts in human-readable units."""
    value = float(max(0, size))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} TB"


def format_timestamp(ts: float | None) -> str:
    """Format POSIX timestamp to local YYYY-MM-DD HH:MM:SS."""
    if not ts:
        return "-"
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, OverflowError, ValueError):
        return "-"


def format_iso_local(iso_str: str | None) -> str:
    """Format an ISO-8601 UTC string into a friendly local time string."""
    if not iso_str:
        return "尚未同步"
    try:
        dt = datetime.fromisoformat(iso_str)
        return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return iso_str


STRATEGY_LABELS: dict[str, str] = {
    "backup_left_to_right": "仅备份（左 → 右，不删右侧）",
    "backup_right_to_left": "仅备份（右 → 左，不删左侧）",
    "mirror_left": "镜像：以左边为准（左 → 右，会删右侧多余文件）",
    "mirror_right": "镜像：以右边为准（右 → 左，会删左侧多余文件）",
    "bidirectional_merge": "双向合并（保留较新，不删除）",
    "skip_all": "全部跳过",
}

DELETE_POLICY_LABELS: dict[str, str] = {
    "trash": "移入回收站（安全默认）",
    "backup": "移动到备份目录 (.syncpulse_backup)",
    "permanent": "永久删除（不可恢复）",
}

COMPARE_MODE_LABELS: dict[str, str] = {
    "smart": "智能校验（速度 + 按需哈希）",
    "hash": "全量 SHA-256 哈希校验",
    "size_mtime": "仅大小与修改时间（最快）",
}

STATUS_LABELS: dict[str, str] = {
    "left_only": "仅左侧有",
    "right_only": "仅右侧有",
    "modified_left_newer": "左侧较新",
    "modified_right_newer": "右侧较新",
    "modified_conflict": "冲突",
    "moved": "位置已移动",
    "identical": "已一致",
}

ACTION_LABELS: dict[str, str] = {
    "copy_left_to_right": "左 → 右",
    "copy_right_to_left": "右 → 左",
    "delete_right": "删除右侧",
    "delete_left": "删除左侧",
    "move_right_to_left_path": "移右侧→左位置",
    "move_left_to_right_path": "移左侧→右位置",
    "skip": "跳过",
}

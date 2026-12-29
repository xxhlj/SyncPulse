"""Qt application bootstrap for SyncPulse."""

from __future__ import annotations

import logging
import sys

from PySide6.QtWidgets import QApplication

from syncpulse import APP_NAME, __version__
from syncpulse.storage.runtime_log import (
    close_runtime_logging,
    install_exception_hooks,
    setup_runtime_logging,
)
from syncpulse.ui.main_window import MainWindow
from syncpulse.ui.theme import APP_STYLESHEET

logger = logging.getLogger(__name__)


def run_gui() -> int:
    """Create the QApplication, apply styling, show MainWindow, and enter event loop."""
    log_path = setup_runtime_logging()
    install_exception_hooks()
    logger.info(
        "%s v%s 启动 | Python %s | 日志文件: %s",
        APP_NAME,
        __version__,
        sys.version.split()[0],
        log_path,
    )
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyleSheet(APP_STYLESHEET)
    window = MainWindow(start_services=True)
    window.show()
    code = app.exec()
    logger.info("%s 退出 | exit_code=%d", APP_NAME, code)
    close_runtime_logging()
    return code

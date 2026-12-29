"""Qt application bootstrap for SyncPulse."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from syncpulse import APP_NAME
from syncpulse.ui.main_window import MainWindow
from syncpulse.ui.theme import APP_STYLESHEET


def run_gui() -> int:
    """Create the QApplication, apply styling, show MainWindow, and enter event loop."""
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyleSheet(APP_STYLESHEET)
    window = MainWindow(start_services=True)
    window.show()
    return app.exec()

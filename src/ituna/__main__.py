from __future__ import annotations

import signal
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from ituna.ui.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Ituna")
    app.setOrganizationName("Ituna")
    window = MainWindow()
    window.show()
    previous_sigint_handler = signal.getsignal(signal.SIGINT)
    shutdown_requested = False

    def request_shutdown(_signal_number, _frame) -> None:
        nonlocal shutdown_requested
        if not shutdown_requested:
            shutdown_requested = True
            QTimer.singleShot(0, window.close)

    signal.signal(signal.SIGINT, request_shutdown)
    try:
        return app.exec()
    finally:
        signal.signal(signal.SIGINT, previous_sigint_handler)


if __name__ == "__main__":
    raise SystemExit(main())


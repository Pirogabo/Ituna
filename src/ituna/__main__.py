from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from ituna.ui.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Ituna")
    app.setOrganizationName("Ituna")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())


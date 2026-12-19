from __future__ import annotations

from concurrent.futures import CancelledError
import os
import threading
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

from ituna.devices.discovery import DeviceDiscoveryService
from ituna.devices.registry import DeviceAdapterRegistry
from ituna.ui.main_window import MainWindow


class _Monitor(QObject):
    devices_changed = Signal()
    status_changed = Signal(str)

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass


class _EmptyAdapter:
    adapter_id = "empty"
    display_name = "Empty test adapter"

    def discover(self, *, cancelled=None):
        return ()

    def inspect(self, device, *, cancelled=None):
        return device


class _PendingSource:
    source_id = "test:pending"

    def __init__(self) -> None:
        self.started = threading.Event()

    def scan(self, *, cancelled=None):
        self.started.set()
        while cancelled is None or not cancelled():
            time.sleep(0.005)
        raise CancelledError()


class MainWindowShutdownIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_close_cancels_pending_scan_without_blocking_and_is_idempotent(self) -> None:
        registry = DeviceAdapterRegistry()
        registry.register(_EmptyAdapter())
        window = MainWindow(DeviceDiscoveryService(registry), _Monitor())
        source = _PendingSource()
        window.show()
        window._add_source(source, "Pending source")
        self.assertTrue(source.started.wait(1), "source scan did not start")

        started = time.monotonic()
        window.close()
        close_duration = time.monotonic() - started
        self.assertLess(close_duration, 0.5)
        self.assertTrue(window._closing)
        window.close()

        def closed() -> bool:
            return window._close_ready and not window.isVisible()

        loop = QEventLoop()
        poll = QTimer()
        poll.setInterval(10)
        poll.timeout.connect(lambda: loop.quit() if closed() else None)
        poll.start()
        if not closed():
            QTimer.singleShot(3000, loop.quit)
            loop.exec()
        poll.stop()
        self.app.processEvents()

        self.assertTrue(closed(), "window did not finish its asynchronous shutdown")
        self.assertEqual(window._scan_workers, {})
        self.assertFalse(window._art_tasks)
        window.deleteLater()
        self.app.processEvents()

    def test_close_stops_local_stream_proxy_without_blocking(self) -> None:
        registry = DeviceAdapterRegistry()
        registry.register(_EmptyAdapter())
        window = MainWindow(DeviceDiscoveryService(registry), _Monitor())
        close_started = time.monotonic()
        window.close()
        self.assertLess(time.monotonic() - close_started, 0.5)
        self.assertTrue(window._closing)
        deadline = time.monotonic() + 3
        while not window._close_ready and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.app.processEvents()

        self.assertTrue(window._close_ready)
        self.assertTrue(window._stream_proxy._stopping)
        window.deleteLater()
        self.app.processEvents()


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

from ituna.devices.discovery import DeviceDiscoveryService
from ituna.devices.models import (
    ConnectionState,
    DeviceInfo,
    DeviceKind,
    InformationConfidence,
)
from ituna.devices.registry import DeviceAdapterRegistry
from ituna.ui.main_window import MainWindow


class _FakeMonitor(QObject):
    devices_changed = Signal()
    status_changed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.started = False

    def start(self) -> None:
        self.started = True
        self.status_changed.emit("Monitor de prueba activo.")

    def stop(self) -> None:
        self.started = False


class _FakeAdapter:
    adapter_id = "fixture-device"
    display_name = "Fixture device"

    def __init__(self) -> None:
        self.devices = (
            DeviceInfo(
                id="fixture:ipod",
                adapter_id=self.adapter_id,
                kind=DeviceKind.IPOD,
                state=ConnectionState.CONNECTED,
                name="Fixture iPod",
                identification_confidence=InformationConfidence.CONFIRMED,
            ),
        )

    def discover(self, *, cancelled=None) -> tuple[DeviceInfo, ...]:
        return self.devices

    def inspect(self, device: DeviceInfo, *, cancelled=None) -> DeviceInfo:
        return device


class DeviceDiscoveryUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _wait_for_scan(self, window: MainWindow) -> None:
        def finished() -> bool:
            return (
                window._device_worker is None
                and "Última detección:" in window.device_page.scan_status.text()
            )

        self.app.processEvents()
        loop = QEventLoop()
        poll = QTimer()
        poll.setInterval(10)
        poll.timeout.connect(lambda: loop.quit() if finished() else None)
        poll.start()
        if not finished():
            QTimer.singleShot(3000, loop.quit)
            loop.exec()
        poll.stop()
        self.app.processEvents()
        self.assertTrue(finished(), "device discovery worker did not finish")
        self.assertIsNone(window._device_worker)

    def test_simulated_device_and_disconnect_event_render_in_window(self) -> None:
        adapter = _FakeAdapter()
        registry = DeviceAdapterRegistry()
        registry.register(adapter)
        monitor = _FakeMonitor()
        window = MainWindow(DeviceDiscoveryService(registry), monitor)
        window.show()

        self._wait_for_scan(window)
        self.assertEqual(window.device_page.devices.count(), 1)
        self.assertIn("Fixture iPod", window.device_page.devices.item(0).text())
        self.assertEqual(
            window.device_page.detail_values["Estado"].text(), "Conectado"
        )
        self.assertEqual(
            window.device_page.monitor_status.text(), "Monitor de prueba activo."
        )

        adapter.devices = ()
        monitor.devices_changed.emit()
        self._wait_for_scan(window)

        self.assertEqual(window.device_page.devices.count(), 1)
        self.assertIn("Desconectado", window.device_page.devices.item(0).text())
        self.assertEqual(
            window.device_page.detail_values["Estado"].text(), "Desconectado"
        )
        self.assertIn("No hay dispositivos conectados", window.device_page.empty_state.text())
        window.close()
        self.assertFalse(monitor.started)


if __name__ == "__main__":
    unittest.main()

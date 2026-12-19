from __future__ import annotations

from concurrent.futures import CancelledError
import unittest
from dataclasses import replace

from ituna.devices.discovery import DeviceDiscoveryService
from ituna.devices.models import (
    ConnectionState,
    DeviceCapability,
    DeviceInfo,
    DeviceKind,
    InformationConfidence,
)
from ituna.devices.ports import DeviceAdapterError
from ituna.devices.registry import DeviceAdapterRegistry


def _device(device_id: str = "test:one") -> DeviceInfo:
    return DeviceInfo(
        id=device_id,
        adapter_id="test-adapter",
        kind=DeviceKind.UNKNOWN,
        state=ConnectionState.CONNECTED,
        capabilities=frozenset({DeviceCapability.READ_DEVICE_INFO}),
        identification_confidence=InformationConfidence.APPROXIMATE,
    )


class _FakeAdapter:
    adapter_id = "test-adapter"
    display_name = "Test adapter"

    def __init__(self) -> None:
        self.devices = (_device(),)
        self.failure: DeviceAdapterError | None = None

    def discover(self, *, cancelled=None) -> tuple[DeviceInfo, ...]:
        if self.failure is not None:
            raise self.failure
        return self.devices

    def inspect(self, device: DeviceInfo, *, cancelled=None) -> DeviceInfo:
        return replace(device, detail="Inspected")


class DeviceModelAndRegistryTests(unittest.TestCase):
    def test_device_fields_can_be_unavailable(self) -> None:
        device = _device()

        self.assertIsNone(device.model)
        self.assertIsNone(device.capacity_bytes)
        self.assertIsNone(device.free_bytes)
        self.assertEqual(
            device.storage_confidence, InformationConfidence.UNAVAILABLE
        )

    def test_device_rejects_inconsistent_storage(self) -> None:
        with self.assertRaises(ValueError):
            DeviceInfo(
                id="test:bad",
                adapter_id="test-adapter",
                kind=DeviceKind.IPOD,
                state=ConnectionState.CONNECTED,
                capacity_bytes=100,
                free_bytes=101,
                storage_confidence=InformationConfidence.CONFIRMED,
            )
        with self.assertRaises(ValueError):
            DeviceInfo(
                id="test:bad-usage",
                adapter_id="test-adapter",
                kind=DeviceKind.IPOD,
                state=ConnectionState.CONNECTED,
                capacity_bytes=100,
                free_bytes=80,
                used_bytes=30,
                storage_confidence=InformationConfidence.CONFIRMED,
            )

    def test_registry_rejects_duplicate_adapter_ids(self) -> None:
        registry = DeviceAdapterRegistry()
        registry.register(_FakeAdapter())

        with self.assertRaises(ValueError):
            registry.register(_FakeAdapter())

    def test_discovery_reports_connect_disconnect_and_preserves_unknown(self) -> None:
        adapter = _FakeAdapter()
        registry = DeviceAdapterRegistry()
        registry.register(adapter)
        service = DeviceDiscoveryService(registry)

        connected = service.discover()
        adapter.devices = ()
        disconnected = service.discover()

        self.assertEqual(
            tuple(device.id for device in connected.newly_detected),
            ("test:one",),
        )
        self.assertEqual(connected.devices[0].kind, DeviceKind.UNKNOWN)
        self.assertEqual(len(disconnected.devices), 0)
        self.assertEqual(disconnected.disconnected[0].id, "test:one")
        self.assertEqual(
            disconnected.disconnected[0].state, ConnectionState.DISCONNECTED
        )

    def test_adapter_error_does_not_report_known_device_as_disconnected(self) -> None:
        adapter = _FakeAdapter()
        registry = DeviceAdapterRegistry()
        registry.register(adapter)
        service = DeviceDiscoveryService(registry)
        service.discover()
        adapter.failure = DeviceAdapterError(
            adapter.adapter_id, "permission denied"
        )

        result = service.discover()

        self.assertEqual(result.disconnected, ())
        self.assertEqual(result.devices[0].state, ConnectionState.INACCESSIBLE)
        self.assertIn("permission denied", result.devices[0].detail or "")
        self.assertEqual(len(result.issues), 1)

    def test_adapter_warning_does_not_confirm_a_known_device_disconnected(self) -> None:
        adapter = _FakeAdapter()
        registry = DeviceAdapterRegistry()
        registry.register(adapter)
        service = DeviceDiscoveryService(registry)
        service.discover()
        adapter.devices = ()
        adapter.issues = ("USB scan was incomplete",)

        result = service.discover()

        self.assertEqual(result.disconnected, ())
        self.assertEqual(result.devices[0].state, ConnectionState.INACCESSIBLE)
        self.assertIn("USB scan was incomplete", result.devices[0].detail or "")

    def test_inspection_is_delegated_to_registered_adapter(self) -> None:
        registry = DeviceAdapterRegistry()
        registry.register(_FakeAdapter())
        service = DeviceDiscoveryService(registry)

        inspected = service.inspect(_device())

        self.assertEqual(inspected.detail, "Inspected")

    def test_cancelled_discovery_does_not_publish_partial_disconnects(self) -> None:
        adapter = _FakeAdapter()
        registry = DeviceAdapterRegistry()
        registry.register(adapter)
        service = DeviceDiscoveryService(registry)
        service.discover()
        adapter.devices = ()
        checks = iter((False, True))

        with self.assertRaises(CancelledError):
            service.discover(cancelled=lambda: next(checks))

        snapshot = service.discover()
        self.assertEqual(snapshot.disconnected[0].id, "test:one")


if __name__ == "__main__":
    unittest.main()

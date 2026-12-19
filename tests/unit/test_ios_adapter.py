from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from ituna.devices.adapters.ios import IOSAdapter
from ituna.devices.discovery import DeviceDiscoveryService
from ituna.devices.linux import LinuxUSBInventory
from ituna.devices.models import (
    ConnectionState,
    DeviceKind,
    InformationConfidence,
)
from ituna.devices.registry import DeviceAdapterRegistry

_UDID = "f" * 40


class _CommandFixture:
    def __init__(
        self,
        *,
        paired: bool = True,
        info_output: str = (
            "DeviceName: Fixture Phone\n"
            "DeviceClass: iPhone\n"
            "HardwareModel: TestHardware1\n"
            "ProductVersion: 17.5\n"
        ),
        info_returncode: int = 0,
        pair_list_returncode: int = 0,
        disk_output: str = "",
        connected: bool = True,
    ) -> None:
        self.paired = paired
        self.info_output = info_output
        self.info_returncode = info_returncode
        self.pair_list_returncode = pair_list_returncode
        self.disk_output = disk_output
        self.connected = connected
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, arguments: list[str], **_kwargs) -> subprocess.CompletedProcess[str]:
        call = tuple(arguments)
        self.calls.append(call)
        if arguments[:2] == ["idevice_id", "-l"]:
            output = f"{_UDID}\n" if self.connected else ""
            return subprocess.CompletedProcess(arguments, 0, output, "")
        if arguments == ["idevicepair", "list"]:
            output = f"{_UDID}\n" if self.paired else ""
            return subprocess.CompletedProcess(
                arguments, self.pair_list_returncode, output, ""
            )
        if arguments[:1] == ["ideviceinfo"] and "-q" in arguments:
            return subprocess.CompletedProcess(arguments, 0, self.disk_output, "")
        if arguments[:1] == ["ideviceinfo"]:
            return subprocess.CompletedProcess(
                arguments, self.info_returncode, self.info_output, "inaccessible"
            )
        raise AssertionError(f"Unexpected command: {arguments}")


class IOSAdapterTests(unittest.TestCase):
    @staticmethod
    def _adapter(runner: _CommandFixture) -> IOSAdapter:
        return IOSAdapter(
            runner=runner,
            executable_lookup=lambda name: f"/usr/bin/{name}",
        )

    def test_inspects_paired_ios_device_without_exposing_udid(self) -> None:
        runner = _CommandFixture()
        device = self._adapter(runner).discover()[0]

        self.assertEqual(device.kind, DeviceKind.IOS)
        self.assertEqual(device.state, ConnectionState.PAIRED)
        self.assertEqual(device.name, "Fixture Phone")
        self.assertEqual(device.system, "iOS")
        self.assertEqual(device.firmware, "17.5")
        self.assertEqual(device.model_identifier, "TestHardware1")
        self.assertNotIn(_UDID, repr(device))
        self.assertTrue(all(call[0] != "ifuse" for call in runner.calls))
        self.assertFalse(any(call[-1:] == ("pair",) for call in runner.calls))
        self.assertTrue(
            any(
                call[0] == "ideviceinfo" and "-s" in call
                for call in runner.calls
            )
        )

    def test_recognizes_iphone_4s_and_preserves_hardware_identifier(self) -> None:
        runner = _CommandFixture(
            info_output=(
                "DeviceName: My iPhone\n"
                "DeviceClass: iPhone\n"
                "HardwareModel: N94AP\n"
                "ProductType: iPhone4,1\n"
                "ProductVersion: 6.1.3\n"
            )
        )

        device = self._adapter(runner).discover()[0]

        self.assertEqual(device.name, "My iPhone")
        self.assertEqual(device.model, "iPhone 4S")
        self.assertEqual(device.model_identifier, "N94AP")
        self.assertEqual(device.firmware, "6.1.3")

    def test_usb_fallback_and_libimobiledevice_share_identity_for_one_phone(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "sys"
            usb_path = root / "bus" / "usb" / "devices" / "1-1"
            usb_path.mkdir(parents=True)
            (usb_path / "idVendor").write_text("05ac", encoding="ascii")
            (usb_path / "idProduct").write_text("12a0", encoding="ascii")
            (usb_path / "manufacturer").write_text("Apple Inc.", encoding="ascii")
            (usb_path / "product").write_text("iPhone", encoding="ascii")
            inventory = LinuxUSBInventory(root)
            fallback = IOSAdapter(
                runner=_CommandFixture(),
                executable_lookup=lambda _name: None,
                inventory=inventory,
            ).discover()[0]
            connected = IOSAdapter(
                runner=_CommandFixture(
                    info_output=(
                        "DeviceName: My iPhone\n"
                        "HardwareModel: N94AP\n"
                        "ProductType: iPhone4,1\n"
                        "ProductVersion: 6.1.3\n"
                    )
                ),
                executable_lookup=lambda name: f"/usr/bin/{name}",
                inventory=inventory,
            ).discover()[0]

        self.assertEqual(fallback.id, connected.id)
        self.assertEqual(connected.model, "iPhone 4S")

    def test_known_phone_is_not_duplicated_by_usb_fallback_after_tool_failure(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "sys"
            usb_path = root / "bus" / "usb" / "devices" / "1-1"
            usb_path.mkdir(parents=True)
            (usb_path / "idVendor").write_text("05ac", encoding="ascii")
            (usb_path / "idProduct").write_text("12a0", encoding="ascii")
            (usb_path / "manufacturer").write_text("Apple Inc.", encoding="ascii")
            (usb_path / "product").write_text("iPhone", encoding="ascii")
            runner = _CommandFixture()
            adapter = IOSAdapter(
                runner=runner,
                executable_lookup=lambda name: f"/usr/bin/{name}",
                inventory=LinuxUSBInventory(root),
            )
            first = adapter.discover()
            runner.connected = False
            second = adapter.discover()

        self.assertEqual(len(first), 1)
        self.assertEqual(second, ())

    def test_discovery_service_does_not_duplicate_usb_fallback_on_usbmuxd_arrival(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "sys"
            usb_path = root / "bus" / "usb" / "devices" / "1-1"
            usb_path.mkdir(parents=True)
            (usb_path / "idVendor").write_text("05ac", encoding="ascii")
            (usb_path / "idProduct").write_text("12a0", encoding="ascii")
            (usb_path / "manufacturer").write_text("Apple Inc.", encoding="ascii")
            (usb_path / "product").write_text("iPhone", encoding="ascii")

            available_tools: set[str] = set()
            adapter = IOSAdapter(
                runner=_CommandFixture(),
                executable_lookup=lambda name: (
                    f"/usr/bin/{name}" if name in available_tools else None
                ),
                inventory=LinuxUSBInventory(root),
            )
            registry = DeviceAdapterRegistry()
            registry.register(adapter)
            service = DeviceDiscoveryService(registry)

            usb_snapshot = service.discover()
            available_tools.update({"idevice_id", "idevicepair"})
            usbmuxd_snapshot = service.discover()

        self.assertEqual(len(usb_snapshot.devices), 1)
        self.assertEqual(len(usbmuxd_snapshot.devices), 1)
        self.assertEqual(
            usb_snapshot.devices[0].id,
            usbmuxd_snapshot.devices[0].id,
        )
        self.assertEqual(usbmuxd_snapshot.newly_detected, ())
        self.assertEqual(usbmuxd_snapshot.devices[0].state, ConnectionState.PAIRED)

    def test_unpaired_device_is_reported_without_querying_or_pairing(self) -> None:
        runner = _CommandFixture(paired=False)
        device = self._adapter(runner).discover()[0]

        self.assertEqual(device.state, ConnectionState.UNPAIRED)
        self.assertIn("no iniciará el emparejamiento", device.detail or "")
        self.assertFalse(any(call[0] == "ideviceinfo" for call in runner.calls))

    def test_paired_but_inaccessible_device_has_an_explanation(self) -> None:
        runner = _CommandFixture(info_returncode=1)
        device = self._adapter(runner).discover()[0]

        self.assertEqual(device.state, ConnectionState.INACCESSIBLE)
        self.assertIn("registro de emparejamiento", device.detail or "")

    def test_pairing_store_failure_never_claims_pairing_or_starts_it(self) -> None:
        runner = _CommandFixture(
            pair_list_returncode=1,
            info_returncode=1,
        )

        device = self._adapter(runner).discover()[0]

        self.assertEqual(device.state, ConnectionState.INACCESSIBLE)
        self.assertNotIn("Existe un registro de emparejamiento", device.detail or "")
        self.assertTrue(
            any("ideviceinfo" in call and "-s" in call for call in runner.calls)
        )
        self.assertFalse(any(call[0] == "ifuse" for call in runner.calls))
        self.assertFalse(
            any(
                call[:1] == ("idevicepair",) and call[-1] != "list"
                for call in runner.calls
            )
        )

    def test_missing_storage_properties_remain_unavailable(self) -> None:
        runner = _CommandFixture()
        device = self._adapter(runner).discover()[0]

        self.assertIsNone(device.capacity_bytes)
        self.assertIsNone(device.free_bytes)
        self.assertEqual(
            device.storage_confidence, InformationConfidence.UNAVAILABLE
        )

    def test_missing_pairing_tool_does_not_claim_device_is_paired(self) -> None:
        runner = _CommandFixture()
        adapter = IOSAdapter(
            runner=runner,
            executable_lookup=lambda name: (
                f"/usr/bin/{name}" if name != "idevicepair" else None
            ),
        )

        device = adapter.discover()[0]

        self.assertEqual(device.state, ConnectionState.CONNECTED)
        self.assertIn("no se pudo confirmar el emparejamiento", device.detail or "")
        self.assertFalse(any(call[0] == "idevicepair" for call in runner.calls))

    def test_reported_storage_is_parsed_and_validated(self) -> None:
        runner = _CommandFixture(
            disk_output=(
                "TotalDataCapacity: 64000000000\n"
                "TotalDataAvailable: 1000000000\n"
            )
        )
        device = self._adapter(runner).discover()[0]

        self.assertEqual(device.capacity_bytes, 64_000_000_000)
        self.assertEqual(device.free_bytes, 1_000_000_000)
        self.assertEqual(device.used_bytes, 63_000_000_000)
        self.assertEqual(
            device.storage_confidence, InformationConfidence.CONFIRMED
        )

    def test_disconnected_device_is_not_invented(self) -> None:
        runner = _CommandFixture(connected=False)
        with tempfile.TemporaryDirectory() as temporary:
            inventory = LinuxUSBInventory(Path(temporary) / "sys")
            adapter = IOSAdapter(
                runner=runner,
                executable_lookup=lambda name: f"/usr/bin/{name}",
                inventory=inventory,
            )

            self.assertEqual(adapter.discover(), ())

    def test_usb_fallback_reports_approximate_ios_without_pairing_data(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "sys"
            device = root / "bus" / "usb" / "devices" / "1-1"
            device.mkdir(parents=True)
            (device / "idVendor").write_text("05ac", encoding="ascii")
            (device / "idProduct").write_text("12a0", encoding="ascii")
            (device / "manufacturer").write_text("Apple Inc.", encoding="ascii")
            (device / "product").write_text("iPhone", encoding="ascii")
            adapter = IOSAdapter(
                runner=_CommandFixture(),
                executable_lookup=lambda _name: None,
                inventory=LinuxUSBInventory(root),
            )

            devices = adapter.discover()

        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0].state, ConnectionState.INACCESSIBLE)
        self.assertEqual(
            devices[0].identification_confidence,
            InformationConfidence.APPROXIMATE,
        )
        self.assertEqual(
            adapter.issues[0],
            "Falta idevice_id; la detección iOS se limita a descriptores USB.",
        )


if __name__ == "__main__":
    unittest.main()

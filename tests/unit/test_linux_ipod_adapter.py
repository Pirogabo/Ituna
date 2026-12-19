from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ituna.devices.adapters.ipod import IPodAdapter
from ituna.devices.linux import (
    LinuxMountTable,
    LinuxUSBDevice,
    LinuxUSBInventory,
)
from ituna.devices.models import (
    DeviceKind,
    InformationConfidence,
)


class LinuxIPodAdapterTests(unittest.TestCase):
    def _fixture(
        self,
        temporary: str,
        *,
        product: str = "iPod",
        with_volume: bool = True,
    ) -> tuple[IPodAdapter, Path]:
        root = Path(temporary)
        sys_root = root / "sys"
        usb_device = sys_root / "devices" / "platform" / "usb1" / "1-2"
        usb_device.mkdir(parents=True)
        (usb_device / "idVendor").write_text("05ac\n", encoding="ascii")
        (usb_device / "idProduct").write_text("1209\n", encoding="ascii")
        (usb_device / "manufacturer").write_text("Apple Inc.\n", encoding="ascii")
        (usb_device / "product").write_text(f"{product}\n", encoding="ascii")
        usb_link = sys_root / "bus" / "usb" / "devices" / "1-2"
        usb_link.parent.mkdir(parents=True)
        usb_link.symlink_to(usb_device)

        mount_point = root / "Mounted iPod"
        if with_volume:
            mount_point.mkdir()
            (mount_point / "iPod_Control").mkdir()
        block_device = (
            usb_device
            / "1-2:1.0"
            / "host0"
            / "target0:0:0"
            / "0:0:0:0"
            / "block"
            / "sda"
            / "sda1"
        )
        block_device.parent.mkdir(parents=True)
        block_device.touch()
        block_link = sys_root / "class" / "block" / "sda1"
        block_link.parent.mkdir(parents=True)
        block_link.symlink_to(block_device)

        escaped_mount = str(mount_point).replace(" ", r"\040")
        mountinfo = root / "mountinfo"
        mountinfo.write_text(
            f"42 1 8:1 / {escaped_mount} rw,relatime - vfat /dev/sda1 rw\n",
            encoding="utf-8",
        )
        return (
            IPodAdapter(
                inventory=LinuxUSBInventory(sys_root),
                mount_table=LinuxMountTable(mountinfo),
            ),
            mount_point,
        )

    def test_detects_mounted_ipod_from_structure_without_database(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            adapter, mount_point = self._fixture(temporary)

            devices = adapter.discover()

            self.assertEqual(len(devices), 1)
            device = devices[0]
            self.assertEqual(device.kind, DeviceKind.IPOD)
            self.assertEqual(device.mount_point, str(mount_point))
            self.assertEqual(device.filesystem, "vfat")
            self.assertIsNotNone(device.capacity_bytes)
            self.assertEqual(
                device.storage_confidence, InformationConfidence.CONFIRMED
            )
            self.assertEqual(device.model, None)

    def test_unmounted_usb_descriptor_is_only_approximate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            adapter, _mount_point = self._fixture(
                temporary, with_volume=False
            )

            devices = adapter.discover()

            self.assertEqual(len(devices), 1)
            self.assertIsNone(devices[0].mount_point)
            self.assertIsNone(devices[0].capacity_bytes)
            self.assertEqual(
                devices[0].identification_confidence,
                InformationConfidence.APPROXIMATE,
            )

    def test_unknown_usb_product_is_not_claimed_as_an_ipod(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            adapter, _mount_point = self._fixture(
                temporary, product="Apple USB keyboard", with_volume=False
            )

            self.assertEqual(adapter.discover(), ())

    def test_ipod_touch_descriptor_is_not_misclassified_as_classic_ipod(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            adapter, _mount_point = self._fixture(
                temporary, product="Apple iPod touch", with_volume=False
            )

            self.assertEqual(adapter.discover(), ())

    def test_usb_serial_produces_opaque_port_independent_device_id(self) -> None:
        first = LinuxUSBDevice(
            "05ac",
            "1209",
            "Apple Inc.",
            "iPod",
            Path("/sys/bus/usb/devices/1-2"),
            serial_number="fixture-serial",
        )
        second = LinuxUSBDevice(
            "05ac",
            "1209",
            "Apple Inc.",
            "iPod",
            Path("/sys/bus/usb/devices/2-1"),
            serial_number="fixture-serial",
        )

        self.assertEqual(IPodAdapter._usb_id(first), IPodAdapter._usb_id(second))
        self.assertNotIn("fixture-serial", IPodAdapter._usb_id(first))
        self.assertNotIn("fixture-serial", repr(first))

    def test_mountinfo_decodes_spaces_and_ignores_malformed_lines(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "mountinfo"
            path.write_text(
                "broken\n"
                "42 1 8:1 / /media/My\\040iPod rw - vfat /dev/sda1 rw\n",
                encoding="utf-8",
            )

            mounts = LinuxMountTable(path).mounts()

            self.assertEqual(len(mounts), 1)
            self.assertEqual(mounts[0].mount_point, Path("/media/My iPod"))
            self.assertEqual(mounts[0].filesystem, "vfat")


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True, slots=True)
class LinuxUSBDevice:
    vendor_id: str
    product_id: str
    manufacturer: str | None
    product: str | None
    sysfs_path: Path
    serial_number: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class LinuxMount:
    mount_point: Path
    filesystem: str
    source: str


class LinuxUSBInventory:
    def __init__(self, sys_root: Path = Path("/sys")) -> None:
        self.sys_root = sys_root
        self.usb_devices_path = sys_root / "bus" / "usb" / "devices"

    def devices(self) -> tuple[LinuxUSBDevice, ...]:
        devices: list[LinuxUSBDevice] = []
        for path in sorted(self.usb_devices_path.iterdir()):
            try:
                vendor_id = self._read_attribute(path / "idVendor")
                product_id = self._read_attribute(path / "idProduct")
            except FileNotFoundError:
                continue
            if not vendor_id or not product_id:
                continue
            devices.append(
                LinuxUSBDevice(
                    vendor_id=vendor_id.casefold(),
                    product_id=product_id.casefold(),
                    manufacturer=self._read_optional(path / "manufacturer"),
                    product=self._read_optional(path / "product"),
                    sysfs_path=path,
                    serial_number=self._read_optional(path / "serial"),
                )
            )
        return tuple(devices)

    def usb_device_for_mount(self, mount: LinuxMount) -> LinuxUSBDevice | None:
        source = Path(mount.source)
        if not source.is_absolute() or not str(source).startswith("/dev/"):
            return None
        block_entry = self.sys_root / "class" / "block" / source.name
        if not block_entry.exists():
            return None
        block_path = block_entry.resolve()
        for device in self.devices():
            usb_path = device.sysfs_path.resolve()
            if usb_path == block_path or usb_path in block_path.parents:
                return device
        return None

    @staticmethod
    def _read_attribute(path: Path) -> str:
        return path.read_text(encoding="utf-8", errors="replace").strip()

    @classmethod
    def _read_optional(cls, path: Path) -> str | None:
        try:
            return cls._read_attribute(path) or None
        except OSError:
            return None


class LinuxMountTable:
    def __init__(self, mountinfo_path: Path = Path("/proc/self/mountinfo")) -> None:
        self.mountinfo_path = mountinfo_path

    def mounts(self) -> tuple[LinuxMount, ...]:
        mounts: list[LinuxMount] = []
        for line in self.mountinfo_path.read_text(
            encoding="utf-8", errors="replace"
        ).splitlines():
            fields = line.split()
            try:
                separator = fields.index("-")
                mount_point = Path(self._unescape(fields[4]))
                filesystem = fields[separator + 1]
                source = self._unescape(fields[separator + 2])
            except (IndexError, ValueError):
                continue
            mounts.append(LinuxMount(mount_point, filesystem, source))
        return tuple(mounts)

    @staticmethod
    def _unescape(value: str) -> str:
        return re.sub(
            r"\\([0-7]{3})",
            lambda match: chr(int(match.group(1), 8)),
            value,
        )

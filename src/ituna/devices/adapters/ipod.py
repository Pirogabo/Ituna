from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import CancelledError
import hashlib
import os
from dataclasses import replace
from pathlib import Path

from ituna.devices.linux import LinuxMount, LinuxMountTable, LinuxUSBDevice, LinuxUSBInventory
from ituna.devices.models import (
    ConnectionState,
    DeviceCapability,
    DeviceInfo,
    DeviceKind,
    InformationConfidence,
)
from ituna.devices.ports import DeviceAdapterError


class IPodAdapter:
    adapter_id = "linux-ipod"
    display_name = "iPod (USB/Linux)"

    def __init__(
        self,
        inventory: LinuxUSBInventory | None = None,
        mount_table: LinuxMountTable | None = None,
    ) -> None:
        self.inventory = inventory or LinuxUSBInventory()
        self.mount_table = mount_table or LinuxMountTable()

    def discover(
        self, *, cancelled: Callable[[], bool] | None = None
    ) -> tuple[DeviceInfo, ...]:
        if cancelled is not None and cancelled():
            raise CancelledError()
        try:
            usb_devices = self.inventory.devices()
            mounts = self.mount_table.mounts()
        except OSError as error:
            raise DeviceAdapterError(
                self.adapter_id, "No se pudo leer la información USB o de montajes."
            ) from error

        ipod_usb = {
            device.sysfs_path.name: device
            for device in usb_devices
            if self._is_ipod_usb(device)
        }
        ipod_volumes = tuple(
            mount
            for mount in mounts
            if (mount.mount_point / "iPod_Control").is_dir()
        )
        assigned_mounts: dict[str, LinuxMount] = {}
        unassigned_mounts: list[LinuxMount] = []
        for mount in ipod_volumes:
            device = self.inventory.usb_device_for_mount(mount)
            if device is None and len(ipod_usb) == 1:
                device = next(iter(ipod_usb.values()))
            if device is not None:
                assigned_mounts[device.sysfs_path.name] = mount
            else:
                unassigned_mounts.append(mount)

        devices: list[DeviceInfo] = []
        for usb_device in ipod_usb.values():
            if cancelled is not None and cancelled():
                raise CancelledError()
            mount = assigned_mounts.get(usb_device.sysfs_path.name)
            device_id = self._usb_id(usb_device)
            confidence = (
                InformationConfidence.CONFIRMED
                if mount is not None
                else InformationConfidence.APPROXIMATE
            )
            device = DeviceInfo(
                id=device_id,
                adapter_id=self.adapter_id,
                kind=DeviceKind.IPOD,
                state=ConnectionState.CONNECTED,
                name=usb_device.product or "iPod (modelo no identificado)",
                model=self._specific_model(usb_device.product),
                model_identifier=f"USB {usb_device.vendor_id}:{usb_device.product_id}",
                manufacturer=usb_device.manufacturer or "Apple",
                filesystem=mount.filesystem if mount is not None else None,
                mount_point=str(mount.mount_point) if mount is not None else None,
                capabilities=frozenset({DeviceCapability.READ_DEVICE_INFO}),
                identification_confidence=confidence,
                detail=(
                    "Volumen iPod reconocido por su estructura iPod_Control."
                    if mount is not None
                    else "iPod probable por su descriptor USB; el modelo no se puede "
                    "confirmar sin un volumen montado."
                ),
            )
            devices.append(self.inspect(device, cancelled=cancelled))

        for mount in unassigned_mounts:
            if cancelled is not None and cancelled():
                raise CancelledError()
            digest = hashlib.sha256(
                f"{mount.source}:{mount.mount_point}".encode("utf-8")
            ).hexdigest()[:20]
            device = DeviceInfo(
                id=f"ipod:volume:{digest}",
                adapter_id=self.adapter_id,
                kind=DeviceKind.IPOD,
                state=ConnectionState.CONNECTED,
                name="Volumen compatible con iPod",
                filesystem=mount.filesystem,
                mount_point=str(mount.mount_point),
                capabilities=frozenset({DeviceCapability.READ_DEVICE_INFO}),
                identification_confidence=InformationConfidence.APPROXIMATE,
                detail=(
                    "Se encontró iPod_Control, pero no se pudo vincular el volumen "
                    "a un dispositivo USB Apple."
                ),
            )
            devices.append(self.inspect(device, cancelled=cancelled))
        return tuple(devices)

    def inspect(
        self,
        device: DeviceInfo,
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> DeviceInfo:
        if cancelled is not None and cancelled():
            raise CancelledError()
        if device.adapter_id != self.adapter_id:
            raise ValueError("Device belongs to a different adapter")
        if device.mount_point is None:
            return device
        try:
            stats = os.statvfs(device.mount_point)
        except OSError:
            return replace(
                device,
                detail=(
                    f"{device.detail or ''} No se pudo consultar el espacio del volumen."
                ).strip(),
            )
        block_size = stats.f_frsize or stats.f_bsize
        capacity = stats.f_blocks * block_size
        free = stats.f_bavail * block_size
        used = (stats.f_blocks - stats.f_bfree) * block_size
        return replace(
            device,
            capacity_bytes=capacity,
            free_bytes=free,
            used_bytes=used,
            capabilities=frozenset(
                {*device.capabilities, DeviceCapability.STORAGE_INFO}
            ),
            storage_confidence=InformationConfidence.CONFIRMED,
        )

    @staticmethod
    def _is_ipod_usb(device: LinuxUSBDevice) -> bool:
        return (
            device.vendor_id == "05ac"
            and device.product is not None
            and "ipod" in device.product.casefold()
            and "touch" not in device.product.casefold()
        )

    @staticmethod
    def _usb_id(device: LinuxUSBDevice) -> str:
        identity = (
            f"{device.vendor_id}:{device.product_id}:serial:{device.serial_number}"
            if device.serial_number
            else (
                f"{device.vendor_id}:{device.product_id}:"
                f"sysfs:{device.sysfs_path.name}"
            )
        )
        digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
        return f"ipod:usb:{digest}"

    @staticmethod
    def _specific_model(product: str | None) -> str | None:
        if product is None:
            return None
        value = product.casefold()
        if "classic" in value or "nano" in value or "mini" in value:
            return product
        return None

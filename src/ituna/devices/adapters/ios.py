from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from collections.abc import Callable
from concurrent.futures import CancelledError
from typing import Any

from ituna.devices.linux import LinuxUSBDevice, LinuxUSBInventory
from ituna.devices.models import (
    ConnectionState,
    DeviceCapability,
    DeviceInfo,
    DeviceKind,
    InformationConfidence,
)
from ituna.devices.ports import DeviceAdapterError

CommandRunner = Callable[..., subprocess.CompletedProcess[str]]


class IOSAdapter:
    adapter_id = "libimobiledevice"
    display_name = "iPhone/iOS (libimobiledevice)"
    _udid_pattern = re.compile(r"[A-Fa-f0-9-]{8,128}\Z")

    def __init__(
        self,
        runner: CommandRunner = subprocess.run,
        executable_lookup: Callable[[str], str | None] = shutil.which,
        inventory: LinuxUSBInventory | None = None,
        timeout: float = 5.0,
    ) -> None:
        if timeout <= 0:
            raise ValueError("Device command timeout must be positive")
        self._runner = runner
        self._executable_lookup = executable_lookup
        self._inventory = inventory or LinuxUSBInventory()
        self._timeout = timeout
        self._udids: dict[str, str] = {}
        self._paired_udids: set[str] | None = None
        self._known_device_ids: set[str] = set()
        self.issues: tuple[str, ...] = ()

    def discover(
        self, *, cancelled: Callable[[], bool] | None = None
    ) -> tuple[DeviceInfo, ...]:
        self._check_cancelled(cancelled)
        self._udids.clear()
        self._paired_udids = None
        self.issues = ()
        if self._executable_lookup("idevice_id") is None:
            self.issues = (
                "Falta idevice_id; la detección iOS se limita a descriptores USB.",
            )
            return self._usb_fallback(cancelled=cancelled)
        try:
            result = self._run("idevice_id", "-l")
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as error:
            self.issues = (self._safe_command_issue(error),)
            return self._usb_fallback(cancelled=cancelled)
        if result.returncode != 0:
            self.issues = (
                "No se pudo consultar usbmuxd; se muestran solo los datos USB "
                "disponibles.",
            )
            return self._usb_fallback(cancelled=cancelled)
        self._check_cancelled(cancelled)

        connected_udids = tuple(
            udid
            for udid in (line.strip() for line in result.stdout.splitlines())
            if self._udid_pattern.fullmatch(udid)
        )
        if connected_udids and self._executable_lookup("idevicepair") is not None:
            self._check_cancelled(cancelled)
            try:
                paired_result = self._run("idevicepair", "list")
            except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
                paired_result = None
            if paired_result is not None and paired_result.returncode == 0:
                self._paired_udids = {
                    line.strip()
                    for line in paired_result.stdout.splitlines()
                    if self._udid_pattern.fullmatch(line.strip())
                }
            else:
                self.issues = (
                    "No se pudo consultar el registro local de emparejamientos; "
                    "se intentará solo una consulta simple que no inicia "
                    "emparejamiento.",
                )
        elif connected_udids:
            self.issues = (
                "idevicepair no está disponible; solo se intentará una consulta "
                "simple que no inicia el emparejamiento.",
            )

        devices: list[DeviceInfo] = []
        usb_devices = self._usb_ios_devices(cancelled=cancelled)
        for udid in connected_udids:
            self._check_cancelled(cancelled)
            device_id = (
                self._usb_device_id(usb_devices[0])
                if len(connected_udids) == 1 and len(usb_devices) == 1
                else self._device_id(udid)
            )
            self._known_device_ids.add(device_id)
            self._udids[device_id] = udid
            devices.append(
                self.inspect(
                    self._connected_candidate(device_id),
                    cancelled=cancelled,
                )
            )

        return (
            tuple(devices)
            if devices
            else self._usb_fallback(cancelled=cancelled)
        )

    def inspect(
        self,
        device: DeviceInfo,
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> DeviceInfo:
        self._check_cancelled(cancelled)
        if device.adapter_id != self.adapter_id:
            raise ValueError("Device belongs to a different adapter")
        udid = self._udids.get(device.id)
        if udid is None:
            return device

        if self._paired_udids is not None and udid not in self._paired_udids:
            return DeviceInfo(
                **self._base_fields(device.id),
                kind=DeviceKind.IOS,
                state=ConnectionState.UNPAIRED,
                name="Dispositivo iOS sin emparejar",
                manufacturer="Apple",
                capabilities=frozenset({DeviceCapability.READ_DEVICE_INFO}),
                identification_confidence=InformationConfidence.CONFIRMED,
                detail=(
                    "No hay un registro de emparejamiento para este ordenador. "
                    "Ituna no iniciará el emparejamiento; autoriza el ordenador "
                    "desde el propio dispositivo y vuelve a actualizar."
                ),
            )
        try:
            info_result = self._run("ideviceinfo", "-s", "-u", udid)
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            info_result = None
        if info_result is None or info_result.returncode != 0:
            if self._paired_udids is None:
                detail = (
                    "No se pudieron consultar los datos del dispositivo sin iniciar "
                    "emparejamiento. Comprueba que esté desbloqueado y que usbmuxd "
                    "tenga permisos."
                )
            else:
                detail = (
                    "Existe un registro de emparejamiento, pero no se pudieron "
                    "consultar los datos. Desbloquéalo y vuelve a actualizar."
                )
            return DeviceInfo(
                **self._base_fields(device.id),
                kind=DeviceKind.IOS,
                state=ConnectionState.INACCESSIBLE,
                name="Dispositivo iOS inaccesible",
                manufacturer="Apple",
                capabilities=frozenset({DeviceCapability.READ_DEVICE_INFO}),
                identification_confidence=InformationConfidence.CONFIRMED,
                detail=detail,
            )

        self._check_cancelled(cancelled)
        properties = self._parse_properties(info_result.stdout)
        disk_properties = self._query_disk_usage(udid, cancelled=cancelled)
        capacity, free = self._storage_values(properties, disk_properties)
        used = capacity - free if capacity is not None and free is not None else None
        model_identifier = properties.get("ProductType") or properties.get("HardwareModel")
        model = self._friendly_model(properties.get("ProductType"))
        model_identifier = properties.get("HardwareModel") or model_identifier
        product_version = properties.get("ProductVersion")
        capabilities = {DeviceCapability.READ_DEVICE_INFO}
        confidence = InformationConfidence.UNAVAILABLE
        if any(value is not None for value in (capacity, free, used)):
            capabilities.add(DeviceCapability.STORAGE_INFO)
            confidence = InformationConfidence.CONFIRMED
        pairing_known = self._paired_udids is not None
        return DeviceInfo(
            **self._base_fields(device.id),
            kind=DeviceKind.IOS,
            state=(
                ConnectionState.PAIRED
                if pairing_known
                else ConnectionState.CONNECTED
            ),
            name=properties.get("DeviceName") or "Dispositivo iOS",
            model=model,
            model_identifier=model_identifier,
            manufacturer="Apple",
            system="iOS" if product_version else None,
            firmware=product_version,
            capacity_bytes=capacity,
            free_bytes=free,
            used_bytes=used,
            capabilities=frozenset(capabilities),
            identification_confidence=InformationConfidence.CONFIRMED,
            storage_confidence=confidence,
            detail=(
                (
                    "Emparejado; el punto de montaje y el sistema de archivos no "
                    "se consultan. Ituna no monta el dispositivo."
                    if pairing_known
                    else "Se obtuvo información en modo simple; no se pudo "
                    "confirmar el emparejamiento. No se monta el dispositivo."
                )
            ),
        )

    def _connected_candidate(self, device_id: str) -> DeviceInfo:
        return DeviceInfo(
            id=device_id,
            adapter_id=self.adapter_id,
            kind=DeviceKind.IOS,
            state=ConnectionState.CONNECTED,
            name="Dispositivo iOS",
            manufacturer="Apple",
            capabilities=frozenset({DeviceCapability.READ_DEVICE_INFO}),
            identification_confidence=InformationConfidence.CONFIRMED,
        )

    def _usb_fallback(
        self, *, cancelled: Callable[[], bool] | None = None
    ) -> tuple[DeviceInfo, ...]:
        if self._known_device_ids:
            return ()
        usb_devices = self._usb_ios_devices(cancelled=cancelled)
        devices: list[DeviceInfo] = []
        for usb_device in usb_devices:
            self._check_cancelled(cancelled)
            devices.append(
                DeviceInfo(
                    id=self._usb_device_id(usb_device),
                    adapter_id=self.adapter_id,
                    kind=DeviceKind.IOS,
                    state=ConnectionState.INACCESSIBLE,
                    name=usb_device.product or "Dispositivo iOS",
                    model_identifier=(
                        f"USB {usb_device.vendor_id}:{usb_device.product_id}"
                    ),
                    manufacturer=usb_device.manufacturer or "Apple",
                    capabilities=frozenset({DeviceCapability.READ_DEVICE_INFO}),
                    identification_confidence=InformationConfidence.APPROXIMATE,
                    detail=(
                        "Dispositivo Apple detectado por USB, pero usbmuxd no "
                        "permitió consultar su emparejamiento o sus datos."
                    ),
                )
            )
        return tuple(devices)

    def _usb_ios_devices(
        self, *, cancelled: Callable[[], bool] | None = None
    ) -> tuple[LinuxUSBDevice, ...]:
        self._check_cancelled(cancelled)
        try:
            usb_devices = self._inventory.devices()
        except OSError:
            return ()
        devices: list[LinuxUSBDevice] = []
        for usb_device in usb_devices:
            self._check_cancelled(cancelled)
            product = (usb_device.product or "").casefold()
            if usb_device.vendor_id != "05ac" or not any(
                name in product for name in ("iphone", "ipad")
            ):
                continue
            devices.append(usb_device)
        return tuple(devices)

    @classmethod
    def _usb_device_id(cls, usb_device: LinuxUSBDevice) -> str:
        identity = cls._usb_identity(usb_device)
        opaque_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]
        return f"ios:usb:{opaque_id}"

    @staticmethod
    def _usb_identity(usb_device: LinuxUSBDevice) -> str:
        return (
                f"{usb_device.vendor_id}:{usb_device.product_id}:"
                f"serial:{usb_device.serial_number}"
                if usb_device.serial_number
                else (
                    f"{usb_device.vendor_id}:{usb_device.product_id}:"
                    f"sysfs:{usb_device.sysfs_path.name}"
                )
            )

    def _query_disk_usage(
        self, udid: str, *, cancelled: Callable[[], bool] | None = None
    ) -> dict[str, str]:
        self._check_cancelled(cancelled)
        try:
            result = self._run(
                "ideviceinfo", "-s", "-u", udid, "-q", "com.apple.disk_usage"
            )
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            return {}
        if result.returncode != 0:
            return {}
        return self._parse_properties(result.stdout)

    def _run(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return self._runner(
            list(arguments),
            capture_output=True,
            text=True,
            timeout=self._timeout,
            check=False,
        )

    @staticmethod
    def _parse_properties(output: str) -> dict[str, str]:
        properties: dict[str, str] = {}
        for line in output.splitlines():
            key, separator, value = line.partition(":")
            if separator:
                properties[key.strip()] = value.strip()
        return properties

    @staticmethod
    def _storage_values(
        properties: dict[str, str], disk_properties: dict[str, str]
    ) -> tuple[int | None, int | None]:
        combined = {**properties, **disk_properties}

        def parse(*keys: str) -> int | None:
            for key in keys:
                value = combined.get(key, "")
                if value.isdecimal():
                    return int(value)
            return None

        capacity = parse("TotalDataCapacity", "TotalDiskCapacity")
        free = parse("TotalDataAvailable", "AmountDataAvailable")
        if capacity is not None and free is not None and free > capacity:
            return None, None
        return capacity, free

    @staticmethod
    def _device_id(udid: str) -> str:
        digest = hashlib.sha256(udid.encode("ascii")).hexdigest()[:24]
        return f"ios:{digest}"

    @staticmethod
    def _friendly_model(product_type: str | None) -> str | None:
        return {
            "iPhone4,1": "iPhone 4S",
        }.get(product_type, product_type)

    @staticmethod
    def _base_fields(device_id: str) -> dict[str, Any]:
        return {
            "id": device_id,
            "adapter_id": IOSAdapter.adapter_id,
        }

    @staticmethod
    def _safe_command_issue(error: Exception) -> str:
        if isinstance(error, subprocess.TimeoutExpired):
            return "idevice_id agotó el tiempo de espera al consultar usbmuxd."
        return "No se pudo ejecutar idevice_id; la detección iOS está limitada."

    @staticmethod
    def _check_cancelled(cancelled: Callable[[], bool] | None) -> None:
        if cancelled is not None and cancelled():
            raise CancelledError()

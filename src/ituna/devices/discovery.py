from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import CancelledError
from dataclasses import replace
from datetime import datetime, timezone

from ituna.devices.models import (
    AdapterIssue,
    ConnectionState,
    DeviceDiscoverySnapshot,
    DeviceInfo,
)
from ituna.devices.ports import DeviceAdapterError
from ituna.devices.registry import DeviceAdapterRegistry


class DeviceDiscoveryService:
    def __init__(self, registry: DeviceAdapterRegistry) -> None:
        self.registry = registry
        self._previous: dict[str, DeviceInfo] = {}

    def discover(
        self, *, cancelled: Callable[[], bool] | None = None
    ) -> DeviceDiscoverySnapshot:
        detected_at = datetime.now(timezone.utc)
        devices: dict[str, DeviceInfo] = {}
        issues: list[AdapterIssue] = []
        failed_adapters: set[str] = set()

        for adapter in self.registry.adapters:
            if cancelled is not None and cancelled():
                raise CancelledError()
            try:
                candidates = adapter.discover(cancelled=cancelled)
            except (DeviceAdapterError, OSError, TimeoutError, ValueError) as error:
                adapter_id = getattr(error, "adapter_id", adapter.adapter_id)
                failed_adapters.add(adapter.adapter_id)
                issues.append(AdapterIssue(adapter_id, str(error)))
                continue
            if cancelled is not None and cancelled():
                raise CancelledError()
            for message in getattr(adapter, "issues", ()):
                failed_adapters.add(adapter.adapter_id)
                issues.append(AdapterIssue(adapter.adapter_id, message))
            for device in candidates:
                if cancelled is not None and cancelled():
                    raise CancelledError()
                if device.adapter_id != adapter.adapter_id:
                    issues.append(
                        AdapterIssue(
                            adapter.adapter_id,
                            "El adaptador devolvió un dispositivo de otro adaptador.",
                        )
                    )
                    continue
                devices.setdefault(device.id, device)

        disconnected: list[DeviceInfo] = []
        newly_detected = tuple(
            device for device_id, device in devices.items()
            if device_id not in self._previous
        )
        for device_id, previous in self._previous.items():
            if device_id in devices:
                continue
            issue = next(
                (issue for issue in issues if issue.adapter_id == previous.adapter_id),
                None,
            )
            if previous.adapter_id in failed_adapters:
                devices[device_id] = replace(
                    previous,
                    state=ConnectionState.INACCESSIBLE,
                    detail=(
                        f"No se pudo confirmar la conexión: {issue.message}"
                        if issue is not None
                        else "No se pudo confirmar la conexión."
                    ),
                )
            else:
                disconnected.append(
                    replace(
                        previous,
                        state=ConnectionState.DISCONNECTED,
                        detail="El dispositivo ya no aparece conectado.",
                    )
                )

        if cancelled is not None and cancelled():
            raise CancelledError()
        self._previous = devices.copy()
        return DeviceDiscoverySnapshot(
            devices=tuple(devices.values()),
            newly_detected=newly_detected,
            disconnected=tuple(disconnected),
            issues=tuple(issues),
            detected_at=detected_at,
        )

    def inspect(self, device: DeviceInfo) -> DeviceInfo:
        adapter = self.registry.get(device.adapter_id)
        return adapter.inspect(device)

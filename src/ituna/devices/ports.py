from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from ituna.devices.models import DeviceInfo


class DeviceAdapterError(Exception):
    def __init__(self, adapter_id: str, message: str) -> None:
        super().__init__(message)
        self.adapter_id = adapter_id


class DeviceAdapter(Protocol):
    adapter_id: str
    display_name: str

    def discover(
        self, *, cancelled: Callable[[], bool] | None = None
    ) -> tuple[DeviceInfo, ...]: ...

    def inspect(
        self,
        device: DeviceInfo,
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> DeviceInfo: ...

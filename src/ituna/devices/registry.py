from __future__ import annotations

from ituna.devices.ports import DeviceAdapter


class DeviceAdapterRegistry:
    def __init__(self) -> None:
        self._adapters: dict[str, DeviceAdapter] = {}

    @property
    def adapters(self) -> tuple[DeviceAdapter, ...]:
        return tuple(self._adapters.values())

    def register(self, adapter: DeviceAdapter) -> None:
        if not adapter.adapter_id:
            raise ValueError("Device adapter ID is required")
        if adapter.adapter_id in self._adapters:
            raise ValueError(f"Device adapter already registered: {adapter.adapter_id}")
        self._adapters[adapter.adapter_id] = adapter

    def get(self, adapter_id: str) -> DeviceAdapter:
        try:
            return self._adapters[adapter_id]
        except KeyError as error:
            raise KeyError(f"Unknown device adapter: {adapter_id}") from error

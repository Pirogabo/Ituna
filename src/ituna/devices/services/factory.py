from __future__ import annotations

from ituna.devices.adapters.ipod import IPodAdapter
from ituna.devices.adapters.ios import IOSAdapter
from ituna.devices.discovery import DeviceDiscoveryService
from ituna.devices.linux import LinuxMountTable, LinuxUSBInventory
from ituna.devices.registry import DeviceAdapterRegistry


def create_linux_device_discovery() -> DeviceDiscoveryService:
    inventory = LinuxUSBInventory()
    registry = DeviceAdapterRegistry()
    registry.register(IOSAdapter(inventory=inventory))
    registry.register(
        IPodAdapter(inventory=inventory, mount_table=LinuxMountTable())
    )
    return DeviceDiscoveryService(registry)

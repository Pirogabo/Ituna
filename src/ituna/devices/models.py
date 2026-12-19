from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum


class DeviceKind(StrEnum):
    IPOD = "ipod"
    IOS = "ios"
    UNKNOWN = "unknown"


class ConnectionState(StrEnum):
    CONNECTED = "connected"
    PAIRED = "paired"
    UNPAIRED = "unpaired"
    INACCESSIBLE = "inaccessible"
    DISCONNECTED = "disconnected"


class InformationConfidence(StrEnum):
    CONFIRMED = "confirmed"
    APPROXIMATE = "approximate"
    UNAVAILABLE = "unavailable"


class DeviceCapability(StrEnum):
    READ_DEVICE_INFO = "read-device-info"
    STORAGE_INFO = "storage-info"


@dataclass(frozen=True, slots=True)
class DeviceInfo:
    id: str
    adapter_id: str
    kind: DeviceKind
    state: ConnectionState
    name: str | None = None
    model: str | None = None
    model_identifier: str | None = None
    manufacturer: str | None = None
    system: str | None = None
    firmware: str | None = None
    capacity_bytes: int | None = None
    free_bytes: int | None = None
    used_bytes: int | None = None
    filesystem: str | None = None
    mount_point: str | None = None
    capabilities: frozenset[DeviceCapability] = field(default_factory=frozenset)
    identification_confidence: InformationConfidence = (
        InformationConfidence.UNAVAILABLE
    )
    storage_confidence: InformationConfidence = InformationConfidence.UNAVAILABLE
    detected_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    detail: str | None = None

    def __post_init__(self) -> None:
        if not self.id or not self.adapter_id:
            raise ValueError("Device and adapter IDs are required")
        for field_name in ("capacity_bytes", "free_bytes", "used_bytes"):
            value = getattr(self, field_name)
            if value is not None and value < 0:
                raise ValueError(f"{field_name} cannot be negative")
        if (
            self.capacity_bytes is not None
            and self.free_bytes is not None
            and self.free_bytes > self.capacity_bytes
        ):
            raise ValueError("Device free space cannot exceed its capacity")
        if (
            self.capacity_bytes is not None
            and self.used_bytes is not None
            and self.used_bytes > self.capacity_bytes
        ):
            raise ValueError("Device used space cannot exceed its capacity")
        if (
            self.capacity_bytes is not None
            and self.free_bytes is not None
            and self.used_bytes is not None
            and self.free_bytes + self.used_bytes > self.capacity_bytes
        ):
            raise ValueError("Device used and free space cannot exceed its capacity")
        storage_known = any(
            value is not None
            for value in (self.capacity_bytes, self.free_bytes, self.used_bytes)
        )
        if storage_known == (
            self.storage_confidence == InformationConfidence.UNAVAILABLE
        ):
            raise ValueError("Storage values and confidence must agree")


@dataclass(frozen=True, slots=True)
class AdapterIssue:
    adapter_id: str
    message: str


@dataclass(frozen=True, slots=True)
class DeviceDiscoverySnapshot:
    devices: tuple[DeviceInfo, ...] = ()
    newly_detected: tuple[DeviceInfo, ...] = ()
    disconnected: tuple[DeviceInfo, ...] = ()
    issues: tuple[AdapterIssue, ...] = ()
    detected_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

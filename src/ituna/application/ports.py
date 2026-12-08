from __future__ import annotations

from pathlib import Path
from typing import Protocol

from ituna.domain.models import Device, LibrarySnapshot, Track


class MusicSource(Protocol):
    source_id: str

    def scan(self) -> LibrarySnapshot: ...

    def download_track(self, track: Track, destination: Path) -> None: ...

    def artwork(self, item_id: str) -> bytes | None: ...


class MusicDestination(Protocol):
    def inspect(self) -> Device: ...

    def read_tracks(self) -> tuple[Track, ...]: ...


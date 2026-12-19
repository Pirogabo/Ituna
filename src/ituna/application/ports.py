from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from ituna.domain.models import Device, LibrarySnapshot, Track


class MusicSource(Protocol):
    source_id: str

    def scan(
        self, *, cancelled: Callable[[], bool] | None = None
    ) -> LibrarySnapshot: ...

    def download_track(
        self,
        track: Track,
        destination: Path,
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> None: ...

    def artwork(self, item_id: str) -> bytes | None: ...


class MusicDestination(Protocol):
    def inspect(self) -> Device: ...

    def read_tracks(self) -> tuple[Track, ...]: ...


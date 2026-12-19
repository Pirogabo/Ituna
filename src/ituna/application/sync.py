from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
import hashlib
import json
import tempfile
from pathlib import Path
from typing import Callable

from ituna.domain.models import Playlist, Track


class SyncOperationType(StrEnum):
    COPY_TRACK = "copy-track"
    WRITE_PLAYLIST = "write-playlist"


class SyncOperationStatus(StrEnum):
    PENDING = "pending"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class SyncTarget:
    id: str
    name: str
    capacity_bytes: int | None = None
    free_bytes: int | None = None
    writable: bool = False
    root: Path | None = None


@dataclass(frozen=True, slots=True)
class DeviceTrackMapping:
    track_id: str
    stable_fingerprint: str
    device_track_id: str
    device_path: str


@dataclass(frozen=True, slots=True)
class PlaylistSyncState:
    device_id: str
    playlist_id: str
    status: str = "selected"


@dataclass(frozen=True, slots=True)
class SyncConflict:
    kind: str
    track_id: str | None
    playlist_id: str
    message: str


@dataclass(frozen=True, slots=True)
class SyncOperation:
    id: str
    operation_type: SyncOperationType
    playlist_id: str
    track_id: str | None = None
    source_path: str | None = None
    status: SyncOperationStatus = SyncOperationStatus.PENDING
    message: str | None = None


@dataclass(frozen=True, slots=True)
class SyncPlan:
    id: str
    target: SyncTarget
    playlist_ids: tuple[str, ...]
    operations: tuple[SyncOperation, ...]
    conflicts: tuple[SyncConflict, ...]
    already_present: tuple[str, ...]
    absent_source_tracks: tuple[str, ...]
    required_bytes: int
    available_bytes: int | None

    @property
    def is_ready(self) -> bool:
        return not any(
            conflict.kind in {"missing-source", "insufficient-space", "unsafe-target"}
            for conflict in self.conflicts
        )


class SyncPlanner:
    def plan(
        self,
        *,
        target: SyncTarget,
        playlists: tuple[Playlist, ...],
        tracks: tuple[Track, ...],
        mappings: tuple[DeviceTrackMapping, ...] = (),
    ) -> SyncPlan:
        tracks_by_id = {track.id: track for track in tracks}
        mappings_by_track = {mapping.track_id: mapping for mapping in mappings}
        mappings_by_fingerprint = {
            mapping.stable_fingerprint: mapping for mapping in mappings
        }
        operations: list[SyncOperation] = []
        conflicts: list[SyncConflict] = []
        already_present: set[str] = set()
        absent_source_tracks: set[str] = set()
        required_bytes = 0
        seen_track_ids: set[str] = set()
        ordered_track_ids: set[str] = set()

        if not target.writable:
            conflicts.append(
                SyncConflict(
                    "unsafe-target",
                    None,
                    "",
                    "Este dispositivo no tiene un adaptador de escritura demostrado.",
                )
            )

        for playlist in playlists:
            for track_id in playlist.track_ids:
                ordered_track_ids.add(track_id)
                track = tracks_by_id.get(track_id)
                if track is None:
                    conflicts.append(
                        SyncConflict(
                            "unmatched-track",
                            track_id,
                            playlist.id,
                            "No se encontró una canción coincidente en la biblioteca.",
                        )
                    )
                    continue
                if track.location is not None:
                    source = Path(track.location)
                    if not source.is_file():
                        absent_source_tracks.add(track.id)
                        conflicts.append(
                            SyncConflict(
                                "missing-source",
                                track.id,
                                playlist.id,
                                "El archivo local ya no está disponible.",
                            )
                        )
                        continue
                elif track.location is None:
                    absent_source_tracks.add(track.id)
                    conflicts.append(
                        SyncConflict(
                            "missing-source",
                            track.id,
                            playlist.id,
                            "La fuente no ofrece un archivo local disponible para copiar.",
                        )
                    )
                    continue

                fingerprint = stable_track_fingerprint(track)
                mapping = mappings_by_track.get(track.id)
                if mapping is None:
                    mapping = mappings_by_fingerprint.get(fingerprint)
                if mapping is not None:
                    already_present.add(track.id)
                    continue

                if track.id in seen_track_ids:
                    continue
                seen_track_ids.add(track.id)
                track_size = track.size_bytes
                if track.location:
                    try:
                        track_size = Path(track.location).stat().st_size
                    except OSError:
                        track_size = track.size_bytes
                if isinstance(track_size, int) and track_size > 0:
                    required_bytes += track_size
                operations.append(
                    SyncOperation(
                        id=f"copy:{stable_track_fingerprint(track)}",
                        operation_type=SyncOperationType.COPY_TRACK,
                        playlist_id=playlist.id,
                        track_id=track.id,
                        source_path=track.location,
                    )
                )

        if target.free_bytes is not None and required_bytes > target.free_bytes:
            conflicts.append(
                SyncConflict(
                    "insufficient-space",
                    None,
                    "",
                    f"Se necesitan {required_bytes} bytes y quedan {target.free_bytes}.",
                )
            )

        unique_operations = tuple(
            dict(
                (operation.id, operation)
                for operation in operations
            ).values()
        )
        operation_list = list(unique_operations)
        for playlist in playlists:
            if len(playlist.track_ids) == 0:
                continue
            operation_list.append(
                SyncOperation(
                    id=f"playlist:{target.id}:{playlist.id}",
                    operation_type=SyncOperationType.WRITE_PLAYLIST,
                    playlist_id=playlist.id,
                )
            )
        unique_operations = tuple(operation_list)
        stable = "|".join(
            (
                target.id,
                *(operation.id for operation in unique_operations),
                *(ordered_track_ids),
            )
        )
        plan_id = hashlib.sha256(stable.encode("utf-8")).hexdigest()[:20]
        return SyncPlan(
            id=plan_id,
            target=target,
            playlist_ids=tuple(playlist.id for playlist in playlists),
            operations=unique_operations,
            conflicts=tuple(conflicts),
            already_present=tuple(sorted(already_present)),
            absent_source_tracks=tuple(sorted(absent_source_tracks)),
            required_bytes=required_bytes,
            available_bytes=target.free_bytes,
        )


class VirtualSyncTarget:
    adapter_id = "ituna-virtual"
    display_name = "Carpeta virtual segura"

    def __init__(self, root: Path) -> None:
        self.root = root.expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._inventory_path = self.root / "ituna-sync.json"
        self._mappings: dict[str, DeviceTrackMapping] = {}
        self._playlist_tracks: dict[str, tuple[str, ...]] = {}
        self._load()

    def sync_target(self) -> SyncTarget:
        usage = self._filesystem_usage()
        return SyncTarget(
            id=f"virtual:{hashlib.sha256(str(self.root).encode()).hexdigest()[:16]}",
            name=f"Destino virtual: {self.root.name}",
            capacity_bytes=usage[0],
            free_bytes=usage[1],
            writable=True,
            root=self.root,
        )

    def mappings(self) -> tuple[DeviceTrackMapping, ...]:
        return tuple(self._mappings.values())

    def execute(
        self,
        plan: SyncPlan,
        tracks: tuple[Track, ...],
        playlists: tuple[Playlist, ...],
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> tuple[SyncOperation, ...]:
        if not plan.target.writable or plan.target.root is None:
            raise PermissionError("The target is not a demonstrated writable virtual target")
        tracks_by_id = {track.id: track for track in tracks}
        playlists_by_id = {playlist.id: playlist for playlist in playlists}
        results: list[SyncOperation] = []
        files_root = plan.target.root / "files"
        files_root.mkdir(parents=True, exist_ok=True)

        for operation in plan.operations:
            if cancelled is not None and cancelled():
                results.append(
                    replace(
                        operation,
                        status=SyncOperationStatus.CANCELLED,
                        message="Operación cancelada.",
                    )
                )
                break
            if operation.operation_type == SyncOperationType.COPY_TRACK:
                track = tracks_by_id.get(operation.track_id or "")
                if track is None or not track.location:
                    results.append(
                        replace(
                            operation,
                            status=SyncOperationStatus.FAILED,
                            message="La canción no tiene una fuente local disponible.",
                        )
                    )
                    continue
                source = Path(track.location)
                if not source.is_file():
                    results.append(
                        replace(
                            operation,
                            status=SyncOperationStatus.FAILED,
                            message="El archivo local ya no existe.",
                        )
                    )
                    continue
                fingerprint = stable_track_fingerprint(track)
                extension = source.suffix or ".audio"
                device_track_id = hashlib.sha256(
                    fingerprint.encode("utf-8")
                ).hexdigest()[:24]
                destination = files_root / f"{device_track_id}{extension}"
                if not destination.exists():
                    temporary = destination.with_name(destination.name + ".part")
                    try:
                        with source.open("rb") as input_file, temporary.open("wb") as output_file:
                            while chunk := input_file.read(1024 * 1024):
                                if cancelled is not None and cancelled():
                                    temporary.unlink(missing_ok=True)
                                    results.append(
                                        replace(
                                            operation,
                                            status=SyncOperationStatus.CANCELLED,
                                            message="Operación cancelada.",
                                        )
                                    )
                                    self._save()
                                    return tuple(results)
                                output_file.write(chunk)
                        temporary.replace(destination)
                    finally:
                        temporary.unlink(missing_ok=True)
                self._mappings[track.id] = DeviceTrackMapping(
                    track_id=track.id,
                    stable_fingerprint=fingerprint,
                    device_track_id=device_track_id,
                    device_path=str(destination),
                )
                results.append(
                    replace(operation, status=SyncOperationStatus.COMPLETED)
                )
                continue
            playlist = playlists_by_id.get(operation.playlist_id)
            if playlist is None:
                results.append(
                    replace(
                        operation,
                        status=SyncOperationStatus.FAILED,
                        message="La playlist no existe.",
                    )
                )
                continue
            self._playlist_tracks[playlist.id] = tuple(
                track_id
                for track_id in playlist.track_ids
                if track_id in self._mappings
            )
            results.append(
                replace(operation, status=SyncOperationStatus.COMPLETED)
            )
        self._save()
        return tuple(results)

    def _filesystem_usage(self) -> tuple[int, int]:
        usage = __import__("shutil").disk_usage(self.root)
        return usage.total, usage.free

    def _load(self) -> None:
        try:
            payload = json.loads(self._inventory_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, UnicodeDecodeError, json.JSONDecodeError):
            return
        if not isinstance(payload, dict):
            return
        for item in payload.get("mappings", ()) if isinstance(payload.get("mappings"), list) else ():
            if not isinstance(item, dict):
                continue
            try:
                mapping = DeviceTrackMapping(
                    track_id=item["track_id"],
                    stable_fingerprint=item["stable_fingerprint"],
                    device_track_id=item["device_track_id"],
                    device_path=item["device_path"],
                )
            except (KeyError, TypeError):
                continue
            self._mappings[mapping.track_id] = mapping
        for playlist_id, track_ids in (
            payload.get("playlists", {}).items()
            if isinstance(payload.get("playlists"), dict)
            else ()
        ):
            if isinstance(playlist_id, str) and isinstance(track_ids, list):
                self._playlist_tracks[playlist_id] = tuple(
                    track_id for track_id in track_ids if isinstance(track_id, str)
                )

    def _save(self) -> None:
        payload = {
            "mappings": [
                {
                    "track_id": mapping.track_id,
                    "stable_fingerprint": mapping.stable_fingerprint,
                    "device_track_id": mapping.device_track_id,
                    "device_path": mapping.device_path,
                }
                for mapping in self._mappings.values()
            ],
            "playlists": self._playlist_tracks,
        }
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=self.root,
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            json.dump(payload, temporary, ensure_ascii=False, indent=2)
            temporary.write("\n")
        temporary_path.replace(self._inventory_path)


def stable_track_fingerprint(track: Track) -> str:
    if track.location:
        path = Path(track.location)
        if path.is_file():
            digest = hashlib.sha256()
            try:
                with path.open("rb") as source:
                    while chunk := source.read(1024 * 1024):
                        digest.update(chunk)
                return f"sha256:{digest.hexdigest()}"
            except OSError:
                pass
    identity = f"{track.source_id}:{track.source_item_id}:{track.size_bytes or 0}"
    return f"stable:{hashlib.sha256(identity.encode('utf-8')).hexdigest()}"

from __future__ import annotations

import json
import tempfile
import uuid
from collections.abc import Iterable
from pathlib import Path

from ituna.domain.models import Playlist, Track


class PlaylistStoreError(Exception):
    pass


class PlaylistStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> tuple[Playlist, ...]:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return ()
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise PlaylistStoreError("No se pudieron leer las playlists locales.") from error
        if not isinstance(payload, list):
            raise PlaylistStoreError("El archivo de playlists tiene un formato inválido.")
        playlists: list[Playlist] = []
        for item in payload:
            if not isinstance(item, dict):
                raise PlaylistStoreError("El archivo de playlists tiene un formato inválido.")
            try:
                playlist_id = item["id"]
                name = item["name"]
                track_ids = item["track_ids"]
            except KeyError as error:
                raise PlaylistStoreError("La playlist guardada está incompleta.") from error
            if (
                not isinstance(playlist_id, str)
                or not playlist_id
                or not isinstance(name, str)
                or not name.strip()
                or not isinstance(track_ids, list)
                or any(not isinstance(track_id, str) for track_id in track_ids)
            ):
                raise PlaylistStoreError("La playlist guardada tiene datos inválidos.")
            playlists.append(
                Playlist(
                    playlist_id,
                    name,
                    tuple(track_ids),
                    "ituna-local",
                    mutable=True,
                    artwork_uri=(
                        item["artwork_uri"]
                        if isinstance(item.get("artwork_uri"), str)
                        else None
                    ),
                )
            )
        return tuple(playlists)

    def save(self, playlists: Iterable[Playlist]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.path.parent,
                delete=False,
            ) as temporary:
                temporary_path = Path(temporary.name)
                json.dump(
                    [
                        {
                            "id": playlist.id,
                            "name": playlist.name,
                            "track_ids": list(playlist.track_ids),
                            "artwork_uri": playlist.artwork_uri,
                        }
                        for playlist in playlists
                        if playlist.mutable and playlist.source_id == "ituna-local"
                    ],
                    temporary,
                    ensure_ascii=False,
                    indent=2,
                )
                temporary.write("\n")
            temporary_path.replace(self.path)
        except OSError as error:
            raise PlaylistStoreError("No se pudieron guardar las playlists.") from error
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    def create(self, name: str, track_ids: tuple[str, ...] = ()) -> Playlist:
        name = name.strip()
        if not name:
            raise ValueError("El nombre de la playlist no puede estar vacío")
        return Playlist(
            f"ituna-local:{uuid.uuid4().hex}",
            name,
            tuple(dict.fromkeys(track_ids)),
            "ituna-local",
            mutable=True,
        )

    def rename(self, playlist: Playlist, name: str) -> Playlist:
        name = name.strip()
        if not playlist.mutable:
            raise PermissionError("Only local playlists can be renamed")
        if not name:
            raise ValueError("El nombre de la playlist no puede estar vacío")
        return Playlist(
            playlist.id,
            name,
            playlist.track_ids,
            playlist.source_id,
            mutable=True,
            artwork_uri=playlist.artwork_uri,
        )

    def replace_tracks(self, playlist: Playlist, track_ids: Iterable[str]) -> Playlist:
        if not playlist.mutable:
            raise PermissionError("Only local playlists can be modified")
        return Playlist(
            playlist.id,
            playlist.name,
            tuple(dict.fromkeys(track_ids)),
            playlist.source_id,
            mutable=True,
            artwork_uri=playlist.artwork_uri,
        )

    def duplicate(self, playlist: Playlist) -> Playlist:
        return Playlist(
            f"ituna-local:{uuid.uuid4().hex}",
            f"{playlist.name} (copia)",
            playlist.track_ids,
            "ituna-local",
            mutable=True,
            artwork_uri=playlist.artwork_uri,
        )

    def export_m3u(
        self,
        playlist: Playlist,
        destination: Path,
        tracks: tuple[Track, ...],
        *,
        extended: bool = True,
    ) -> None:
        tracks_by_id = {track.id: track for track in tracks}
        destination.parent.mkdir(parents=True, exist_ok=True)
        lines = ["#EXTM3U"] if extended else []
        for track_id in playlist.track_ids:
            track = tracks_by_id.get(track_id)
            if track is None or not track.location:
                continue
            path = Path(track.location)
            if not path.is_file():
                continue
            if extended:
                duration = int(track.duration_seconds or -1)
                lines.append(f"#EXTINF:{duration},{track.title}")
            lines.append(str(path))
        temporary = destination.with_name(destination.name + ".part")
        try:
            temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)

    def import_m3u(
        self,
        name: str,
        source: Path,
        tracks: tuple[Track, ...],
    ) -> Playlist:
        if not source.is_file():
            raise ValueError("The playlist file is not available")
        tracks_by_location = {
            str(Path(track.location).resolve()).casefold(): track.id
            for track in tracks
            if track.location
        }
        track_ids: list[str] = []
        for line in source.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            candidate = Path(line)
            if not candidate.is_absolute():
                candidate = source.parent / candidate
            try:
                resolved = str(candidate.resolve()).casefold()
            except OSError:
                resolved = str(candidate).casefold()
            track_id = tracks_by_location.get(resolved)
            if track_id is not None:
                track_ids.append(track_id)
        return self.create(name, tuple(track_ids))

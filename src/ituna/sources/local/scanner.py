from __future__ import annotations

import base64
from collections.abc import Callable
from concurrent.futures import CancelledError
import hashlib
import mimetypes
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from mutagen import File as open_audio
from mutagen import MutagenError

from ituna.domain.models import (
    Album,
    Artist,
    DuplicateGroup,
    LibrarySnapshot,
    MusicLibrary,
    Playlist,
    Track,
)

SUPPORTED_EXTENSIONS = frozenset(
    {".flac", ".mp3", ".aac", ".m4a", ".alac", ".ogg", ".oga", ".opus", ".wav"}
)
PLAYLIST_EXTENSIONS = frozenset({".m3u", ".m3u8", ".pls"})
_CODECS = {
    ".aac": "aac",
    ".alac": "alac",
    ".flac": "flac",
    ".mp3": "mp3",
    ".oga": "vorbis",
    ".ogg": "vorbis",
    ".opus": "opus",
    ".wav": "pcm",
}


class LocalScanError(Exception):
    pass


class LocalLibrarySource:
    def __init__(self, root: Path, cache_directory: Path) -> None:
        self.root = root.expanduser().resolve()
        if not self.root.is_dir():
            raise ValueError(f"Music folder does not exist: {self.root}")
        digest = hashlib.sha256(str(self.root).encode("utf-8")).hexdigest()[:20]
        self.source_id = f"local:{digest}"
        self.cache_directory = cache_directory
        self.watched_paths: tuple[str, ...] = (str(self.root),)
        self.scan_warnings: tuple[str, ...] = ()

    def scan(
        self, *, cancelled: Callable[[], bool] | None = None
    ) -> LibrarySnapshot:
        files: list[Path] = []
        playlist_files: list[Path] = []
        watched: set[str] = {str(self.root)}
        warnings: list[str] = []
        visited_directories: set[tuple[int, int]] = set()

        def check_cancelled() -> None:
            if cancelled is not None and cancelled():
                raise CancelledError()

        def record_walk_error(error: OSError) -> None:
            warnings.append(f"{error.filename or self.root}: {error}")

        for directory, subdirectories, filenames in os.walk(
            self.root, followlinks=True, onerror=record_walk_error
        ):
            check_cancelled()
            current = Path(directory)
            try:
                stat = current.stat()
            except OSError as error:
                record_walk_error(error)
                subdirectories.clear()
                continue
            identity = (stat.st_dev, stat.st_ino)
            if identity in visited_directories:
                subdirectories.clear()
                filenames.clear()
                continue
            visited_directories.add(identity)
            subdirectories[:] = sorted(subdirectories)
            watched.add(str(current))
            for name in sorted(filenames):
                check_cancelled()
                path = current / name
                if path.suffix.casefold() in SUPPORTED_EXTENSIONS:
                    files.append(path)
                    watched.add(str(path))
                elif path.suffix.casefold() in PLAYLIST_EXTENSIONS:
                    playlist_files.append(path)
                    watched.add(str(path))

        artists: dict[str, Artist] = {}
        albums: dict[str, Album] = {}
        tracks: list[Track] = []
        content_tracks: dict[str, list[str]] = {}
        for path in files:
            check_cancelled()
            try:
                track, album, artist_records, content_hash = self._read_track(
                    path, cancelled=cancelled
                )
            except (LocalScanError, OSError, MutagenError, ValueError) as error:
                warnings.append(f"{path}: {error}")
                continue
            tracks.append(track)
            content_tracks.setdefault(content_hash, []).append(track.id)
            artists.update({artist.id: artist for artist in artist_records})
            if album is not None:
                current_album = albums.get(album.id)
                if current_album is None or (
                    current_album.artwork_uri is None and album.artwork_uri is not None
                ):
                    albums[album.id] = album

        duplicates = tuple(
            DuplicateGroup(digest, tuple(track_ids))
            for digest, track_ids in content_tracks.items()
            if len(track_ids) > 1
        )
        tracks_by_location = {
            str(Path(track.location).resolve()): track.id
            for track in tracks
            if track.location is not None
        }
        playlists: list[Playlist] = []
        for path in playlist_files:
            check_cancelled()
            playlist = self._read_playlist(path, tracks_by_location, warnings)
            if playlist is not None:
                playlists.append(playlist)
        self.watched_paths = tuple(sorted(watched))
        self.scan_warnings = tuple(warnings)
        library = MusicLibrary(
            id=f"{self.source_id}:library",
            name=self.root.name or str(self.root),
            source_id=self.source_id,
            collection_type="music",
        )
        return LibrarySnapshot(
            libraries=(library,),
            artists=tuple(artists.values()),
            albums=tuple(albums.values()),
            tracks=tuple(tracks),
            playlists=tuple(playlists),
            duplicates=duplicates,
        )

    def download_track(
        self,
        track: Track,
        destination: Path,
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> None:
        if track.source_id != self.source_id or track.location is None:
            raise ValueError("Track does not belong to this local source")
        source = Path(track.location)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(destination.name + ".part")
        try:
            with source.open("rb") as input_file, temporary.open("wb") as output_file:
                while chunk := input_file.read(1024 * 1024):
                    if cancelled is not None and cancelled():
                        raise CancelledError()
                    output_file.write(chunk)
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)

    def artwork(self, item_id: str) -> bytes | None:
        path = Path(item_id)
        if not path.is_file():
            return None
        return path.read_bytes()

    def playback_path(self, track: Track) -> Path:
        if track.source_id != self.source_id or track.location is None:
            raise ValueError("Track does not belong to this local source")
        path = Path(track.location)
        if not path.is_file():
            raise LocalScanError(f"Audio file is no longer available: {path}")
        return path

    def _read_track(
        self,
        path: Path,
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> tuple[Track, Album | None, tuple[Artist, ...], str]:
        try:
            audio = open_audio(path, easy=True)
        except MutagenError:
            raise
        if audio is None or audio.info is None:
            raise LocalScanError("Unsupported or unreadable audio file")
        tags = audio.tags or {}

        title = self._tag(tags, "title") or path.stem
        artist_names = self._tag_values(tags, "artist")
        album_artist_names = (
            self._tag_values(tags, "albumartist")
            or self._tag_values(tags, "album artist")
            or artist_names
        )
        album_title = self._tag(tags, "album")
        year = self._year(self._tag(tags, "date") or self._tag(tags, "originaldate"))
        genre = self._tag(tags, "genre")
        artist_records = tuple(
            self._artist(name) for name in dict.fromkeys(artist_names)
        )
        album_artist_records = tuple(
            self._artist(name) for name in dict.fromkeys(album_artist_names)
        )

        artwork_path = self._artwork_for(path)
        album: Album | None = None
        album_id: str | None = None
        if album_title:
            album_identity = (
                f"{'|'.join(name.casefold() for name in album_artist_names)}"
                f"|{album_title.casefold()}"
            )
            album_id = self._entity_id("album", album_identity)
            album = Album(
                id=album_id,
                title=album_title,
                artist_ids=tuple(item.id for item in album_artist_records),
                year=year,
                artwork_uri=str(artwork_path) if artwork_path else None,
                source_id=self.source_id,
                source_item_id=str(path.parent),
            )

        stat = path.stat()
        file_digest = self._file_sha256(path, cancelled=cancelled)
        stable_path_id = hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:24]
        mime_type = mimetypes.guess_type(path.name)[0] or "audio/unknown"
        info = audio.info
        bitrate = getattr(info, "bitrate", None)
        duration = getattr(info, "length", None)
        track = Track(
            id=f"{self.source_id}:track:{stable_path_id}",
            title=title,
            artist_ids=tuple(item.id for item in artist_records),
            album_id=album_id,
            duration_seconds=float(duration) if duration is not None else None,
            source_id=self.source_id,
            source_item_id=str(path),
            media_type=mime_type,
            size_bytes=stat.st_size,
            genre=genre,
            year=year,
            codec=self._codec(audio, path),
            bitrate_bps=int(bitrate) if isinstance(bitrate, (int, float)) else None,
            format=path.suffix.removeprefix(".").casefold(),
            artwork_uri=str(artwork_path) if artwork_path else None,
            location=str(path),
        )
        return track, album, artist_records + album_artist_records, file_digest

    def _artist(self, name: str) -> Artist:
        return Artist(self._entity_id("artist", name.casefold()), name)

    def _read_playlist(
        self,
        path: Path,
        tracks_by_location: dict[str, str],
        warnings: list[str],
    ) -> Playlist | None:
        try:
            lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        except OSError as error:
            warnings.append(f"{path}: {error}")
            return None

        if path.suffix.casefold() == ".pls":
            entries = []
            for line in lines:
                key, separator, value = line.partition("=")
                match = re.fullmatch(r"file(\d+)", key.strip(), re.IGNORECASE)
                if separator and match:
                    entries.append((int(match.group(1)), value.strip()))
            locations = [value for _, value in sorted(entries)]
        else:
            locations = [
                line.strip()
                for line in lines
                if line.strip() and not line.lstrip().startswith("#")
            ]

        track_ids: list[str] = []
        for location in locations:
            track_path = Path(location).expanduser()
            if not track_path.is_absolute():
                track_path = path.parent / track_path
            track_id = tracks_by_location.get(str(track_path.resolve()))
            if track_id is not None:
                track_ids.append(track_id)
        digest = hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:24]
        return Playlist(
            id=f"{self.source_id}:playlist:{digest}",
            name=path.stem,
            track_ids=tuple(track_ids),
            source_id=self.source_id,
        )

    def _entity_id(self, kind: str, identity: str) -> str:
        digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]
        return f"{self.source_id}:{kind}:{digest}"

    @staticmethod
    def _tag_values(tags: Any, key: str) -> list[str]:
        aliases = {
            "title": ("title", "TIT2"),
            "artist": ("artist", "TPE1"),
            "album": ("album", "TALB"),
            "albumartist": ("albumartist", "album artist", "TPE2"),
            "album artist": ("album artist", "albumartist", "TPE2"),
            "genre": ("genre", "TCON"),
            "date": ("date", "TDRC", "TYER"),
            "originaldate": ("originaldate", "TORY"),
        }
        values: list[Any] = []
        for alias in aliases.get(key.casefold(), (key,)):
            value = tags.get(alias, [])
            if hasattr(value, "text"):
                value = value.text
            if isinstance(value, (str, bytes)):
                values.append(value)
            elif isinstance(value, (list, tuple)):
                values.extend(value)
        result: list[str] = []
        for value in values:
            if hasattr(value, "text"):
                value = value.text
            if isinstance(value, (list, tuple)):
                value = value[0] if value else None
            if isinstance(value, bytes):
                value = value.decode("utf-8", errors="replace")
            if isinstance(value, str) and value.strip():
                result.append(value.strip())
        return result

    @classmethod
    def _tag(cls, tags: Any, key: str) -> str | None:
        values = cls._tag_values(tags, key)
        return values[0] if values else None

    @staticmethod
    def _year(value: str | None) -> int | None:
        if value is None:
            return None
        match = re.match(r"\s*(\d{4})", value)
        return int(match.group(1)) if match else None

    @staticmethod
    def _codec(audio: Any, path: Path) -> str:
        codec = getattr(audio.info, "codec", None)
        if isinstance(codec, str) and codec:
            return codec.casefold()
        return _CODECS.get(path.suffix.casefold(), path.suffix.removeprefix(".").casefold())

    def _artwork_for(self, path: Path) -> Path | None:
        for name in ("cover", "folder"):
            for suffix in (".jpg", ".jpeg", ".png", ".webp"):
                image = path.parent / f"{name}{suffix}"
                if image.is_file():
                    return image
        try:
            raw_audio = open_audio(path)
        except MutagenError:
            return None
        if raw_audio is None:
            return None
        embedded = self._embedded_art(raw_audio)
        if embedded is None:
            return None
        return self._store_artwork(embedded)

    @staticmethod
    def _embedded_art(audio: Any) -> bytes | None:
        pictures = getattr(audio, "pictures", None)
        if pictures:
            data = getattr(pictures[0], "data", None)
            if isinstance(data, bytes):
                return data

        tags = getattr(audio, "tags", None)
        if tags is None:
            return None
        getall = getattr(tags, "getall", None)
        if callable(getall):
            for picture in getall("APIC"):
                data = getattr(picture, "data", None)
                if isinstance(data, bytes):
                    return data
        covers = tags.get("covr") if hasattr(tags, "get") else None
        if isinstance(covers, (list, tuple)) and covers:
            data = bytes(covers[0])
            return data or None

        for key in ("metadata_block_picture", "coverart"):
            encoded = tags.get(key) if hasattr(tags, "get") else None
            if isinstance(encoded, (list, tuple)):
                encoded = encoded[0] if encoded else None
            if isinstance(encoded, str):
                try:
                    decoded = base64.b64decode(encoded, validate=True)
                except ValueError:
                    continue
                if key == "coverart":
                    return decoded or None
                try:
                    from mutagen.flac import Picture

                    return Picture(decoded).data
                except (MutagenError, ValueError):
                    continue
        return None

    def _store_artwork(self, data: bytes) -> Path:
        digest = hashlib.sha256(data).hexdigest()
        extension = self._image_extension(data)
        directory = self.cache_directory / "artwork"
        directory.mkdir(parents=True, exist_ok=True)
        destination = directory / f"{digest}{extension}"
        if destination.exists():
            return destination
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temporary:
            temporary.write(data)
            temporary_path = Path(temporary.name)
        try:
            temporary_path.replace(destination)
        finally:
            temporary_path.unlink(missing_ok=True)
        return destination

    @staticmethod
    def _image_extension(data: bytes) -> str:
        if data.startswith(b"\xff\xd8\xff"):
            return ".jpg"
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return ".png"
        if data.startswith((b"GIF87a", b"GIF89a")):
            return ".gif"
        if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            return ".webp"
        return ".img"

    @staticmethod
    def _file_sha256(
        path: Path, *, cancelled: Callable[[], bool] | None = None
    ) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as media_file:
            while chunk := media_file.read(1024 * 1024):
                if cancelled is not None and cancelled():
                    raise CancelledError()
                digest.update(chunk)
        return digest.hexdigest()


from __future__ import annotations

import hashlib
import tempfile
from collections.abc import Callable
from concurrent.futures import CancelledError
from pathlib import Path
from urllib.parse import quote
from urllib.response import addinfourl

from ituna.domain.models import (
    Album,
    Artist,
    LibrarySnapshot,
    MusicLibrary,
    Playlist,
    Track,
)
from ituna.sources.jellyfin.client import JellyfinClient, JellyfinError, JellyfinSession

_ITEM_FIELDS = "MediaSources,MediaStreams,Path,Genres"
_PAGE_SIZE = 200


class JellyfinSource:
    def __init__(
        self,
        client: JellyfinClient,
        session: JellyfinSession,
        cache_directory: Path,
    ) -> None:
        self.client = client
        self.session = session
        self.cache_directory = cache_directory
        self.source_id = f"jellyfin:{session.server.server_id}:{session.user_id}"

    def scan(
        self, *, cancelled: Callable[[], bool] | None = None
    ) -> LibrarySnapshot:
        views_response = self.client.get_json(
            "/UserViews",
            session=self.session,
            query={"userId": self.session.user_id, "includeHidden": False},
            cancelled=cancelled,
        )
        views = self._items_response(views_response, "views")
        music_views = [
            view
            for view in views
            if view.get("CollectionType") == "music"
            and isinstance(view.get("Id"), str)
        ]
        libraries = tuple(
            MusicLibrary(
                id=f"{self.source_id}:library:{view['Id']}",
                name=self._required_string(view, "Name", "music library"),
                source_id=self.source_id,
                collection_type="music",
            )
            for view in music_views
        )

        raw_tracks: list[dict[str, object]] = []
        for view in music_views:
            raw_tracks.extend(
                self.client.iter_items(
                    session=self.session,
                    page_size=_PAGE_SIZE,
                    query={
                        "userId": self.session.user_id,
                        "parentId": str(view["Id"]),
                        "recursive": True,
                        "includeItemTypes": "Audio",
                        "fields": _ITEM_FIELDS,
                        "enableImages": True,
                    },
                    cancelled=cancelled,
                )
            )
        if cancelled is not None and cancelled():
            raise CancelledError()
        tracks, albums, artists = self._map_audio_items(raw_tracks, cancelled)
        playlists = self._load_playlists(cancelled)
        return LibrarySnapshot(
            libraries=libraries,
            artists=tuple(artists.values()),
            albums=tuple(albums.values()),
            tracks=tracks,
            playlists=playlists,
        )

    def artwork(self, item_id: str) -> bytes | None:
        if not item_id:
            return None
        image_key = hashlib.sha256(
            f"{self.source_id}:{item_id}".encode("utf-8")
        ).hexdigest()
        directory = self.cache_directory / "artwork"
        cached_paths = tuple(directory.glob(f"{image_key}.*"))
        if cached_paths:
            return cached_paths[0].read_bytes()
        try:
            image = self.client.get_image(item_id, session=self.session)
        except JellyfinError as error:
            if error.status_code == 404:
                return None
            raise
        if not image:
            return None
        directory.mkdir(parents=True, exist_ok=True)
        destination = directory / f"{image_key}{self._image_extension(image)}"
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temporary:
            temporary.write(image)
            temporary_path = Path(temporary.name)
        try:
            temporary_path.replace(destination)
        finally:
            temporary_path.unlink(missing_ok=True)
        return image

    def cached_track_path(self, track: Track) -> Path:
        if track.source_id != self.source_id:
            raise ValueError("Track belongs to a different source")
        digest = hashlib.sha256(
            f"{self.source_id}:{track.source_item_id}".encode("utf-8")
        ).hexdigest()
        extension = (track.format or "audio").casefold().lstrip(".")
        if extension not in {"aac", "flac", "m4a", "mp3", "ogg", "opus", "wav"}:
            extension = "audio"
        return self.cache_directory / "audio" / f"{digest}.{extension}"

    def download_track(
        self,
        track: Track,
        destination: Path,
        *,
        cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int | None], None] | None = None,
    ) -> None:
        if track.source_id != self.source_id:
            raise ValueError("Track belongs to a different source")
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(destination.name + ".part")
        try:
            self.client.download_item(
                track.source_item_id,
                temporary,
                session=self.session,
                cancelled=cancelled,
                progress=progress,
            )
            if temporary.stat().st_size == 0:
                raise JellyfinError("Jellyfin returned an empty media file")
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)

    def open_audio_stream(
        self, track: Track, *, byte_range: str | None = None
    ) -> addinfourl:
        if track.source_id != self.source_id:
            raise ValueError("Track belongs to a different source")
        return self.client.open_audio_stream(
            track.source_item_id,
            session=self.session,
            byte_range=byte_range,
        )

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

    def _load_playlists(
        self, cancelled: Callable[[], bool] | None = None
    ) -> tuple[Playlist, ...]:
        playlist_items = self.client.iter_items(
            session=self.session,
            page_size=_PAGE_SIZE,
            query={
                "userId": self.session.user_id,
                "includeItemTypes": "Playlist",
                "recursive": True,
                "enableImages": True,
            },
            cancelled=cancelled,
        )
        playlists: list[Playlist] = []
        for item in playlist_items:
            if cancelled is not None and cancelled():
                raise CancelledError()
            playlist_item_id = item.get("Id")
            if not isinstance(playlist_item_id, str):
                continue
            response = self.client.get_json(
                f"/Playlists/{quote(playlist_item_id, safe='')}/Items",
                session=self.session,
                query={"userId": self.session.user_id},
                cancelled=cancelled,
            )
            entries = self._items_response(response, "playlist items")
            track_ids = tuple(
                self._track_id(entry["Id"])
                for entry in entries
                if entry.get("Type") == "Audio" and isinstance(entry.get("Id"), str)
            )
            playlists.append(
                Playlist(
                    id=f"{self.source_id}:playlist:{playlist_item_id}",
                    name=self._required_string(item, "Name", "playlist"),
                    track_ids=track_ids,
                    source_id=self.source_id,
                )
            )
        return tuple(playlists)

    def _map_audio_items(
        self,
        items: list[dict[str, object]],
        cancelled: Callable[[], bool] | None = None,
    ) -> tuple[tuple[Track, ...], dict[str, Album], dict[str, Artist]]:
        artists: dict[str, Artist] = {}
        albums: dict[str, Album] = {}
        tracks: dict[str, Track] = {}
        for item in items:
            if cancelled is not None and cancelled():
                raise CancelledError()
            item_id = item.get("Id")
            if not isinstance(item_id, str):
                continue
            item_artists = self._artist_entries(item)
            artist_ids: list[str] = []
            for entry in item_artists:
                artist_id = self._entity_id("artist", entry.get("Id"), entry["Name"])
                artist_ids.append(artist_id)
                artists.setdefault(artist_id, Artist(artist_id, entry["Name"]))

            album_title = item.get("Album")
            album_id: str | None = None
            if isinstance(album_title, str) and album_title:
                native_album_id = item.get("AlbumId")
                album_id = self._entity_id(
                    "album",
                    native_album_id,
                    f"{album_title}:{','.join(artist_ids)}",
                )
                album_artist_entries = self._album_artist_entries(item) or item_artists
                album_artist_ids: list[str] = []
                for entry in album_artist_entries:
                    artist_id = self._entity_id(
                        "artist", entry.get("Id"), entry["Name"]
                    )
                    album_artist_ids.append(artist_id)
                    artists.setdefault(artist_id, Artist(artist_id, entry["Name"]))
                primary_image_tag = item.get("AlbumPrimaryImageTag")
                image_tags = item.get("ImageTags")
                artwork_available = bool(primary_image_tag) or (
                    isinstance(image_tags, dict) and bool(image_tags.get("Primary"))
                )
                albums.setdefault(
                    album_id,
                    Album(
                        id=album_id,
                        title=album_title,
                        artist_ids=tuple(album_artist_ids),
                        year=self._year(item.get("ProductionYear")),
                        source_id=self.source_id,
                        source_item_id=(
                            str(native_album_id)
                            if isinstance(native_album_id, str)
                            else None
                        ),
                        artwork_item_id=(
                            str(native_album_id)
                            if artwork_available and isinstance(native_album_id, str)
                            else None
                        ),
                    ),
                )

            track_id = self._track_id(item_id)
            tracks[track_id] = self._track(item, track_id, item_id, artist_ids, album_id)
        return tuple(tracks.values()), albums, artists

    def _track(
        self,
        item: dict[str, object],
        track_id: str,
        native_id: str,
        artist_ids: list[str],
        album_id: str | None,
    ) -> Track:
        sources = item.get("MediaSources")
        source = sources[0] if isinstance(sources, list) and sources else {}
        if not isinstance(source, dict):
            source = {}
        streams = source.get("MediaStreams")
        if not isinstance(streams, list):
            streams = item.get("MediaStreams")
        audio_stream = next(
            (
                stream
                for stream in streams
                if isinstance(stream, dict) and stream.get("Type") == "Audio"
            ),
            {},
        ) if isinstance(streams, list) else {}
        if not isinstance(audio_stream, dict):
            audio_stream = {}
        size = source.get("Size")
        if not isinstance(size, int):
            size = None
        bitrate = audio_stream.get("BitRate") or source.get("Bitrate")
        if not isinstance(bitrate, int):
            bitrate = None
        media_container = source.get("Container") or item.get("Container")
        run_time_ticks = item.get("RunTimeTicks") or source.get("RunTimeTicks")
        duration = (
            run_time_ticks / 10_000_000
            if isinstance(run_time_ticks, (int, float))
            else None
        )
        genres = item.get("Genres")
        genre = next(
            (value for value in genres if isinstance(value, str)), None
        ) if isinstance(genres, list) else None
        return Track(
            id=track_id,
            title=self._required_string(item, "Name", "audio item"),
            artist_ids=tuple(artist_ids),
            album_id=album_id,
            duration_seconds=duration,
            source_id=self.source_id,
            source_item_id=native_id,
            media_type="audio",
            size_bytes=size,
            genre=genre,
            year=self._year(item.get("ProductionYear")),
            codec=audio_stream.get("Codec") if isinstance(audio_stream.get("Codec"), str) else None,
            bitrate_bps=bitrate,
            format=(
                str(media_container).lower()
                if isinstance(media_container, str)
                else None
            ),
        )

    def _artist_entries(self, item: dict[str, object]) -> list[dict[str, str]]:
        entries = self._named_entries(item.get("ArtistItems"))
        if entries:
            return entries
        names = item.get("Artists")
        if isinstance(names, list):
            return [{"Name": name} for name in names if isinstance(name, str) and name]
        album_artist = item.get("AlbumArtist")
        if isinstance(album_artist, str) and album_artist:
            return [{"Name": album_artist}]
        return []

    def _album_artist_entries(self, item: dict[str, object]) -> list[dict[str, str]]:
        entries = self._named_entries(item.get("AlbumArtists"))
        if entries:
            return entries
        name = item.get("AlbumArtist")
        return [{"Name": name}] if isinstance(name, str) and name else []

    @staticmethod
    def _named_entries(value: object) -> list[dict[str, str]]:
        if not isinstance(value, list):
            return []
        entries: list[dict[str, str]] = []
        for item in value:
            if not isinstance(item, dict):
                continue
            name, native_id = item.get("Name"), item.get("Id")
            if isinstance(name, str) and name:
                entry = {"Name": name}
                if isinstance(native_id, str):
                    entry["Id"] = native_id
                entries.append(entry)
        return entries

    def _entity_id(self, kind: str, native_id: object, fallback: str) -> str:
        if isinstance(native_id, str) and native_id:
            return f"{self.source_id}:{kind}:{native_id}"
        digest = hashlib.sha256(fallback.casefold().encode("utf-8")).hexdigest()[:20]
        return f"{self.source_id}:{kind}:derived:{digest}"

    def _track_id(self, native_id: str) -> str:
        return f"{self.source_id}:track:{native_id}"

    @staticmethod
    def _items_response(response: object, description: str) -> list[dict[str, object]]:
        if not isinstance(response, dict) or not isinstance(response.get("Items"), list):
            raise JellyfinError(f"Jellyfin returned invalid {description}")
        items = response["Items"]
        if any(not isinstance(item, dict) for item in items):
            raise JellyfinError(f"Jellyfin returned invalid {description}")
        return items

    @staticmethod
    def _required_string(
        item: dict[str, object], key: str, description: str
    ) -> str:
        value = item.get(key)
        if not isinstance(value, str) or not value:
            raise JellyfinError(f"Jellyfin {description} is missing {key}")
        return value

    @staticmethod
    def _year(value: object) -> int | None:
        if isinstance(value, int) and value >= 0:
            return value
        if isinstance(value, str) and value[:4].isdigit():
            return int(value[:4])
        return None


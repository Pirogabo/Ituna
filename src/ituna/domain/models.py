from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Artist:
    id: str
    name: str
    artwork_item_id: str | None = None

    def __post_init__(self) -> None:
        if not self.id or not self.name:
            raise ValueError("Artist id and name are required")


@dataclass(frozen=True, slots=True)
class Album:
    id: str
    title: str
    artist_ids: tuple[str, ...]
    year: int | None = None
    artwork_uri: str | None = None
    source_id: str = ""
    source_item_id: str | None = None
    artwork_item_id: str | None = None

    def __post_init__(self) -> None:
        if not self.id or not self.title:
            raise ValueError("Album id and title are required")
        if self.year is not None and self.year < 0:
            raise ValueError("Album year cannot be negative")


@dataclass(frozen=True, slots=True)
class Track:
    id: str
    title: str
    artist_ids: tuple[str, ...]
    album_id: str | None
    duration_seconds: float | None
    source_id: str
    source_item_id: str
    media_type: str
    size_bytes: int | None = None
    genre: str | None = None
    year: int | None = None
    codec: str | None = None
    bitrate_bps: int | None = None
    format: str | None = None
    artwork_uri: str | None = None
    location: str | None = None

    def __post_init__(self) -> None:
        if not self.id or not self.title or not self.source_id or not self.source_item_id:
            raise ValueError("Track identity, title and source are required")
        if self.duration_seconds is not None and self.duration_seconds < 0:
            raise ValueError("Track duration cannot be negative")
        if self.size_bytes is not None and self.size_bytes < 0:
            raise ValueError("Track size cannot be negative")
        if self.bitrate_bps is not None and self.bitrate_bps < 0:
            raise ValueError("Track bitrate cannot be negative")
        if self.year is not None and self.year < 0:
            raise ValueError("Track year cannot be negative")


@dataclass(frozen=True, slots=True)
class Playlist:
    id: str
    name: str
    track_ids: tuple[str, ...]
    source_id: str
    mutable: bool = False
    artwork_uri: str | None = None

    def __post_init__(self) -> None:
        if not self.id or not self.name or not self.source_id:
            raise ValueError("Playlist identity, name and source are required")


@dataclass(frozen=True, slots=True)
class Device:
    id: str
    name: str
    kind: str
    capacity_bytes: int
    free_bytes: int
    track_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.id or not self.name or not self.kind:
            raise ValueError("Device identity, name and kind are required")
        if self.capacity_bytes < 0 or self.free_bytes < 0:
            raise ValueError("Device capacity cannot be negative")
        if self.free_bytes > self.capacity_bytes:
            raise ValueError("Device free space cannot exceed capacity")


@dataclass(frozen=True, slots=True)
class DuplicateGroup:
    sha256: str
    track_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.sha256 or len(self.track_ids) < 2:
            raise ValueError("A duplicate group needs a hash and at least two tracks")


@dataclass(frozen=True, slots=True)
class MusicLibrary:
    id: str
    name: str
    source_id: str
    collection_type: str

    def __post_init__(self) -> None:
        if not self.id or not self.name or not self.source_id or not self.collection_type:
            raise ValueError("Library identity, name, source and type are required")


@dataclass(frozen=True, slots=True)
class LibrarySnapshot:
    libraries: tuple[MusicLibrary, ...] = ()
    artists: tuple[Artist, ...] = ()
    albums: tuple[Album, ...] = ()
    tracks: tuple[Track, ...] = ()
    playlists: tuple[Playlist, ...] = ()
    duplicates: tuple[DuplicateGroup, ...] = ()

    @classmethod
    def combine(cls, *snapshots: LibrarySnapshot) -> LibrarySnapshot:
        return cls(
            libraries=tuple(
                {
                    item.id: item
                    for snapshot in snapshots
                    for item in snapshot.libraries
                }.values()
            ),
            artists=tuple(
                {item.id: item for snapshot in snapshots for item in snapshot.artists}.values()
            ),
            albums=tuple(
                {item.id: item for snapshot in snapshots for item in snapshot.albums}.values()
            ),
            tracks=tuple(
                {item.id: item for snapshot in snapshots for item in snapshot.tracks}.values()
            ),
            playlists=tuple(
                {
                    item.id: item
                    for snapshot in snapshots
                    for item in snapshot.playlists
                }.values()
            ),
            duplicates=tuple(
                group for snapshot in snapshots for group in snapshot.duplicates
            ),
        )


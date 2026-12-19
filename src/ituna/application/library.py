from __future__ import annotations

from ituna.domain.models import Album, Artist, LibrarySnapshot, Playlist, Track


class LibraryCatalog:
    def __init__(self) -> None:
        self._snapshots: dict[str, LibrarySnapshot] = {}

    def replace_source(self, source_id: str, snapshot: LibrarySnapshot) -> None:
        self._snapshots[source_id] = snapshot

    def remove_source(self, source_id: str) -> None:
        self._snapshots.pop(source_id, None)

    def snapshot(self, source_id: str | None = None) -> LibrarySnapshot:
        if source_id is not None:
            return self._snapshots.get(source_id, LibrarySnapshot())
        return LibrarySnapshot.combine(*self._snapshots.values())

    def search(
        self, query: str, source_id: str | None = None
    ) -> tuple[Track, ...]:
        needle = query.strip().casefold()
        snapshot = self.snapshot(source_id)
        if not needle:
            return snapshot.tracks
        artists = {artist.id: artist.name for artist in snapshot.artists}
        albums = {album.id: album.title for album in snapshot.albums}
        album_artists = {
            album.id: " ".join(
                artists.get(artist_id, "") for artist_id in album.artist_ids
            )
            for album in snapshot.albums
        }
        playlist_track_ids = {
            track_id
            for playlist in snapshot.playlists
            if needle in playlist.name.casefold()
            for track_id in playlist.track_ids
        }
        return tuple(
            track
            for track in snapshot.tracks
            if track.id in playlist_track_ids
            or needle
            in " ".join(
                (
                    track.title,
                    track.genre or "",
                    track.format or "",
                    albums.get(track.album_id or "", ""),
                    album_artists.get(track.album_id or "", ""),
                    *(artists.get(artist_id, "") for artist_id in track.artist_ids),
                )
            ).casefold()
        )

    def tracks_for_album(
        self, album: Album, source_id: str | None = None
    ) -> tuple[Track, ...]:
        return tuple(
            track
            for track in self.snapshot(source_id).tracks
            if track.album_id == album.id
        )

    def tracks_for_artist(
        self, artist: Artist, source_id: str | None = None
    ) -> tuple[Track, ...]:
        snapshot = self.snapshot(source_id)
        albums_by_id = {album.id: album for album in snapshot.albums}
        return tuple(
            track for track in snapshot.tracks
            if artist.id in track.artist_ids
            or (
                track.album_id in albums_by_id
                and artist.id in albums_by_id[track.album_id].artist_ids
            )
        )

    def tracks_for_playlist(
        self, playlist: Playlist, source_id: str | None = None
    ) -> tuple[Track, ...]:
        tracks_by_id = {
            track.id: track for track in self.snapshot(source_id).tracks
        }
        return tuple(
            tracks_by_id[track_id]
            for track_id in playlist.track_ids
            if track_id in tracks_by_id
        )


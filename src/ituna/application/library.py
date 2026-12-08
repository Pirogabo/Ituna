from __future__ import annotations

from ituna.domain.models import Album, Artist, LibrarySnapshot, Playlist, Track


class LibraryCatalog:
    def __init__(self) -> None:
        self._snapshots: dict[str, LibrarySnapshot] = {}

    def replace_source(self, source_id: str, snapshot: LibrarySnapshot) -> None:
        self._snapshots[source_id] = snapshot

    def remove_source(self, source_id: str) -> None:
        self._snapshots.pop(source_id, None)

    def snapshot(self) -> LibrarySnapshot:
        return LibrarySnapshot.combine(*self._snapshots.values())

    def search(self, query: str) -> tuple[Track, ...]:
        needle = query.strip().casefold()
        snapshot = self.snapshot()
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
        return tuple(
            track
            for track in snapshot.tracks
            if needle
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

    def tracks_for_album(self, album: Album) -> tuple[Track, ...]:
        return tuple(track for track in self.snapshot().tracks if track.album_id == album.id)

    def tracks_for_artist(self, artist: Artist) -> tuple[Track, ...]:
        snapshot = self.snapshot()
        albums_by_id = {album.id: album for album in snapshot.albums}
        return tuple(
            track for track in snapshot.tracks
            if artist.id in track.artist_ids
            or (
                track.album_id in albums_by_id
                and artist.id in albums_by_id[track.album_id].artist_ids
            )
        )

    def tracks_for_playlist(self, playlist: Playlist) -> tuple[Track, ...]:
        tracks_by_id = {track.id: track for track in self.snapshot().tracks}
        return tuple(
            tracks_by_id[track_id]
            for track_id in playlist.track_ids
            if track_id in tracks_by_id
        )


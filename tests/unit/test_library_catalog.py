import unittest

from ituna.application.library import LibraryCatalog
from ituna.domain.models import Album, Artist, LibrarySnapshot, Playlist, Track


class LibraryCatalogTests(unittest.TestCase):
    def test_snapshot_and_search_can_be_limited_to_one_source(self) -> None:
        first = Track(
            "first:track",
            "First",
            (),
            None,
            90,
            "first",
            "first-item",
            "audio/flac",
        )
        second = Track(
            "second:track",
            "Second",
            (),
            None,
            90,
            "second",
            "second-item",
            "audio/mp3",
        )
        catalog = LibraryCatalog()
        catalog.replace_source("first", LibrarySnapshot(tracks=(first,)))
        catalog.replace_source("second", LibrarySnapshot(tracks=(second,)))

        self.assertEqual(catalog.snapshot("first").tracks, (first,))
        self.assertEqual(catalog.search("second", source_id="second"), (second,))
        self.assertEqual(catalog.snapshot("unknown").tracks, ())

    def test_search_matches_track_artist_album_and_genre(self) -> None:
        artist = Artist("artist-1", "Blue Artist")
        album = Album("album-1", "Night Record", (artist.id,))
        track = Track(
            "track-1",
            "Quiet Song",
            (artist.id,),
            album.id,
            90,
            "local",
            "/music/quiet.flac",
            "audio/flac",
            genre="Ambient",
            format="flac",
        )
        catalog = LibraryCatalog()
        catalog.replace_source(
            "local", LibrarySnapshot(artists=(artist,), albums=(album,), tracks=(track,))
        )

        self.assertEqual(catalog.search("blue"), (track,))
        self.assertEqual(catalog.search("night record"), (track,))
        self.assertEqual(catalog.search("ambient"), (track,))
        catalog.replace_source(
            "local",
            LibrarySnapshot(
                artists=(artist,),
                albums=(album,),
                tracks=(track,),
                playlists=(Playlist("playlist", "Evening Mix", (track.id,), "local"),),
            ),
        )
        self.assertEqual(catalog.search("evening mix"), (track,))
        self.assertEqual(catalog.search("not present"), ())

    def test_album_artist_search_and_artist_tracks_include_compilations(self) -> None:
        album_artist = Artist("album-artist", "Compilation Curator")
        track_artist = Artist("track-artist", "Guest Singer")
        album = Album("compilation", "Various Songs", (album_artist.id,))
        track = Track(
            "track",
            "Featured Song",
            (track_artist.id,),
            album.id,
            180,
            "local",
            "/music/featured.flac",
            "audio/flac",
        )
        catalog = LibraryCatalog()
        catalog.replace_source(
            "local",
            LibrarySnapshot(
                artists=(album_artist, track_artist),
                albums=(album,),
                tracks=(track,),
            ),
        )

        self.assertEqual(catalog.search("compilation curator"), (track,))
        self.assertEqual(catalog.tracks_for_artist(album_artist), (track,))


if __name__ == "__main__":
    unittest.main()

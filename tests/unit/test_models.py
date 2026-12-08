import unittest

from ituna.domain.models import Album, Artist, Device, Playlist, Track


class MusicModelTests(unittest.TestCase):
    def test_models_keep_identity_and_relationships(self) -> None:
        artist = Artist("artist-1", "Example Artist")
        album = Album("album-1", "Example Album", (artist.id,), year=2024)
        track = Track(
            "track-1",
            "Example Track",
            (artist.id,),
            album.id,
            180.5,
            "jellyfin",
            "media-1",
            "audio/flac",
            size_bytes=1024,
        )
        playlist = Playlist("playlist-1", "Favorites", (track.id,), "jellyfin")

        self.assertEqual(album.artist_ids, (artist.id,))
        self.assertEqual(playlist.track_ids, (track.id,))
        self.assertEqual(track.size_bytes, 1024)

    def test_device_rejects_impossible_free_space(self) -> None:
        with self.assertRaises(ValueError):
            Device("device-1", "iPod", "ipod-video", 100, 101)

    def test_track_rejects_negative_duration(self) -> None:
        with self.assertRaises(ValueError):
            Track("track-1", "Track", (), None, -1, "local", "file-1", "audio/flac")


if __name__ == "__main__":
    unittest.main()


import tempfile
import unittest
from pathlib import Path

from ituna.domain.models import Track
from ituna.storage.playlists import PlaylistStore


class PlaylistStoreTests(unittest.TestCase):
    def test_create_edit_duplicate_export_import_and_reorder(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = PlaylistStore(root / "playlists.json")
            track_a = root / "A.flac"
            track_b = root / "B.flac"
            track_a.write_bytes(b"a")
            track_b.write_bytes(b"b")
            tracks = (
                Track("a", "A", (), None, 10, "local", str(track_a), "audio/flac", location=str(track_a), format="flac"),
                Track("b", "B", (), None, 20, "local", str(track_b), "audio/flac", location=str(track_b), format="flac"),
            )

            playlist = store.create("Road", ("a", "b"))
            store.save((playlist,))
            self.assertEqual(store.load()[0].track_ids, ("a", "b"))
            renamed = store.rename(playlist, "Viaje")
            reordered = store.replace_tracks(renamed, ("b", "a"))
            duplicated = store.duplicate(reordered)
            store.save((reordered, duplicated))
            self.assertEqual(store.load()[1].name, "Viaje (copia)")

            export = root / "road.m3u"
            store.export_m3u(reordered, export, tracks)
            imported = store.import_m3u("Importada", export, tracks)
            self.assertEqual(imported.track_ids, ("b", "a"))


if __name__ == "__main__":
    unittest.main()

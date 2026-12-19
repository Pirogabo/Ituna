from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ituna.storage.downloads import DownloadsStore, DownloadsStoreError


class DownloadsStoreTests(unittest.TestCase):
    def test_round_trips_track_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            store = DownloadsStore(Path(temporary) / "config" / "downloads.json")
            downloads = {
                "jellyfin:track:one": Path(temporary) / "My Music" / "song.flac"
            }

            self.assertEqual(store.load(), {})
            store.save(downloads)

            self.assertEqual(store.load(), downloads)

    def test_invalid_manifest_is_reported_without_replacement(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "downloads.json"
            original = '{"track": 7}'
            path.write_text(original, encoding="utf-8")
            store = DownloadsStore(path)

            with self.assertRaises(DownloadsStoreError):
                store.load()

            self.assertEqual(path.read_text(encoding="utf-8"), original)


if __name__ == "__main__":
    unittest.main()

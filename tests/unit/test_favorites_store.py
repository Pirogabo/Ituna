from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ituna.storage.favorites import FavoritesStore, FavoritesStoreError


class FavoritesStoreTests(unittest.TestCase):
    def test_round_trips_stable_track_ids_and_empty_store(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            store = FavoritesStore(Path(temporary) / "config" / "favorites.json")

            self.assertEqual(store.load(), frozenset())
            store.save(frozenset({"local:track:1", "jellyfin:server:user:track:2"}))

            self.assertEqual(
                store.load(),
                frozenset({"local:track:1", "jellyfin:server:user:track:2"}),
            )

    def test_rejects_corrupted_favorite_data_instead_of_overwriting_it(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "favorites.json"
            path.write_text('{"unexpected": "shape"}', encoding="utf-8")
            store = FavoritesStore(path)

            with self.assertRaises(FavoritesStoreError):
                store.load()

            self.assertEqual(path.read_text(encoding="utf-8"), '{"unexpected": "shape"}')


if __name__ == "__main__":
    unittest.main()

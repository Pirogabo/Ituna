from __future__ import annotations

from concurrent.futures import CancelledError
import shutil
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from wave import open as open_wave

from mutagen.id3 import APIC, TALB, TCON, TDRC, TIT2, TPE1
from mutagen.mp3 import MP3
from mutagen.wave import WAVE

from ituna.sources.local.scanner import LocalLibrarySource


def _tagged_mp3(path: Path, *, title: str, album: str) -> None:
    frame = bytes.fromhex("fffb9064") + bytes(413)
    path.write_bytes(frame * 10)
    audio = MP3(path)
    audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text=title))
    audio.tags.add(TPE1(encoding=3, text=["MP3 Artist"]))
    audio.tags.add(TALB(encoding=3, text=album))
    audio.save()


def _png_pixel() -> bytes:
    def chunk(name: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + name
            + data
            + struct.pack(">I", zlib.crc32(name + data) & 0xFFFFFFFF)
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00\xff"))
        + chunk(b"IEND", b"")
    )


def _tagged_wave(path: Path) -> None:
    with open_wave(str(path), "wb") as audio_file:
        audio_file.setnchannels(1)
        audio_file.setsampwidth(2)
        audio_file.setframerate(8000)
        audio_file.writeframes(b"\x00\x00" * 8000)
    audio = WAVE(path)
    audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text="Tagged Song"))
    audio.tags.add(TPE1(encoding=3, text=["Tagged Artist"]))
    audio.tags.add(TALB(encoding=3, text="Tagged Album"))
    audio.tags.add(TCON(encoding=3, text="Jazz"))
    audio.tags.add(TDRC(encoding=3, text="2023"))
    audio.tags.add(
        APIC(encoding=3, mime="image/png", type=3, desc="cover", data=_png_pixel())
    )
    audio.save()


class LocalLibraryScannerTests(unittest.TestCase):
    def test_scans_tags_artwork_and_exact_duplicate_audio(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "Music"
            root.mkdir()
            first = root / "first.wav"
            second = root / "copy.wav"
            _tagged_wave(first)
            shutil.copyfile(first, second)
            source = LocalLibrarySource(root, Path(temporary) / "cache")

            snapshot = source.scan()

            self.assertEqual(len(snapshot.tracks), 2)
            track = snapshot.tracks[0]
            self.assertEqual(track.title, "Tagged Song")
            self.assertEqual(track.genre, "Jazz")
            self.assertEqual(track.year, 2023)
            self.assertEqual(track.duration_seconds, 1)
            self.assertEqual(track.format, "wav")
            self.assertEqual(track.codec, "pcm")
            self.assertEqual(track.artist_ids, (snapshot.artists[0].id,))
            self.assertEqual(snapshot.albums[0].title, "Tagged Album")
            self.assertTrue(snapshot.albums[0].artwork_uri)
            self.assertTrue(Path(snapshot.albums[0].artwork_uri).is_file())
            self.assertEqual(len(snapshot.duplicates), 1)
            self.assertEqual(len(snapshot.duplicates[0].track_ids), 2)

    def test_ignores_non_audio_files_without_hiding_scan_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "Music"
            root.mkdir()
            (root / "notes.txt").write_text("not audio", encoding="utf-8")
            broken = root / "broken.flac"
            broken.write_bytes(b"not a flac file")
            source = LocalLibrarySource(root, Path(temporary) / "cache")

            snapshot = source.scan()

            self.assertEqual(snapshot.tracks, ())
            self.assertTrue(source.scan_warnings)
            self.assertIn("broken.flac", source.scan_warnings[0])

    def test_reads_m3u_and_pls_playlist_order_from_scanned_tracks(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "Music"
            root.mkdir()
            first = root / "first.wav"
            second = root / "second.wav"
            _tagged_wave(first)
            _tagged_wave(second)
            (root / "favorites.m3u8").write_text(
                "#EXTM3U\nsecond.wav\nmissing.wav\nfirst.wav\n", encoding="utf-8"
            )
            (root / "roadtrip.pls").write_text(
                "[playlist]\nFile2=second.wav\nFile1=first.wav\nNumberOfEntries=2\n",
                encoding="utf-8",
            )
            source = LocalLibrarySource(root, Path(temporary) / "cache")

            snapshot = source.scan()

            tracks_by_path = {track.location: track.id for track in snapshot.tracks}
            playlists = {playlist.name: playlist for playlist in snapshot.playlists}
            self.assertEqual(
                playlists["favorites"].track_ids,
                (tracks_by_path[str(second)], tracks_by_path[str(first)]),
            )
            self.assertEqual(
                playlists["roadtrip"].track_ids,
                (tracks_by_path[str(first)], tracks_by_path[str(second)]),
            )
            self.assertIn(str(root / "favorites.m3u8"), source.watched_paths)

    def test_scans_nested_unicode_and_hidden_album_folders_by_audio_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "Music"
            first_album = root / "Álbum especial" / "Disco 1"
            hidden_album = root / ".copied from iPhone" / "Live"
            first_album.mkdir(parents=True)
            hidden_album.mkdir(parents=True)
            _tagged_wave(first_album / "canción número 1.wav")
            _tagged_mp3(
                hidden_album / "live performance.mp3",
                title="Live Song",
                album="Live Album",
            )
            (root / "notes.txt").write_text("not music", encoding="utf-8")
            (root / "broken.flac").write_bytes(b"not flac")
            try:
                (root / "loop").symlink_to(root, target_is_directory=True)
            except (NotImplementedError, OSError):
                pass
            source = LocalLibrarySource(root, Path(temporary) / "cache")

            snapshot = source.scan()

            self.assertEqual(
                {track.title for track in snapshot.tracks},
                {"Tagged Song", "Live Song"},
            )
            self.assertEqual(
                {track.format for track in snapshot.tracks}, {"wav", "mp3"}
            )
            self.assertEqual(
                {album.title for album in snapshot.albums},
                {"Tagged Album", "Live Album"},
            )
            self.assertIn(str(first_album), source.watched_paths)
            self.assertIn(str(hidden_album), source.watched_paths)
            self.assertTrue(any("broken.flac" in item for item in source.scan_warnings))

    def test_scan_cancellation_interrupts_recursive_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "Music"
            root.mkdir()
            source = LocalLibrarySource(root, Path(temporary) / "cache")

            with self.assertRaises(CancelledError):
                source.scan(cancelled=lambda: True)


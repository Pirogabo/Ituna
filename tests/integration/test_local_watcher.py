from __future__ import annotations

import tempfile
import unittest
import wave
from pathlib import Path

from PySide6.QtCore import (
    QCoreApplication,
    QEventLoop,
    QTimer,
    qInstallMessageHandler,
)

from ituna.application.local_watch import LocalLibraryWatcher
from ituna.sources.local.scanner import LocalLibrarySource


class LocalLibraryWatcherIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_directory_change_requests_rescan_and_new_track_is_found(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "Music"
            root.mkdir()
            source = LocalLibrarySource(root, Path(temporary) / "cache")
            source.scan()
            watcher = LocalLibraryWatcher()
            watcher.update_paths(source.watched_paths)
            loop = QEventLoop()
            rescan_count = []

            def stop_loop() -> None:
                rescan_count.append(1)
                loop.quit()

            watcher.rescan_requested.connect(stop_loop)
            QTimer.singleShot(3000, loop.quit)

            file_path = root / "new.wav"
            with wave.open(str(file_path), "wb") as audio_file:
                audio_file.setnchannels(1)
                audio_file.setsampwidth(2)
                audio_file.setframerate(8000)
                audio_file.writeframes(b"\x00\x00" * 800)
            loop.exec()

            self.assertTrue(rescan_count, "filesystem change did not request a rescan")
            snapshot = source.scan()
            self.assertEqual(len(snapshot.tracks), 1)
            watcher.update_paths(source.watched_paths)

    def test_empty_paths_do_not_call_watcher_with_an_empty_list(self) -> None:
        watcher = LocalLibraryWatcher()
        messages: list[str] = []
        previous_handler = qInstallMessageHandler(
            lambda _kind, _context, message: messages.append(message)
        )
        try:
            watcher.update_paths(())
            watcher.update_paths(("",))
        finally:
            qInstallMessageHandler(previous_handler)

        self.assertEqual(watcher._watcher.files(), [])
        self.assertEqual(watcher._watcher.directories(), [])
        self.assertFalse(any("addPaths: list is empty" in item for item in messages))
        watcher.stop()


if __name__ == "__main__":
    unittest.main()

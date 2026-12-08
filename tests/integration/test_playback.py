from __future__ import annotations

import tempfile
import unittest
import wave
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer, QUrl
from PySide6.QtMultimedia import QMediaPlayer

from ituna.domain.models import Track
from ituna.media.player import PlaybackController


class PlaybackIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_local_wave_loads_through_qt_multimedia(self) -> None:
        if not QMediaPlayer().isAvailable():
            self.skipTest("Qt Multimedia backend is unavailable")
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "tone.wav"
            with wave.open(str(path), "wb") as audio_file:
                audio_file.setnchannels(1)
                audio_file.setsampwidth(2)
                audio_file.setframerate(8000)
                audio_file.writeframes(b"\x00\x00" * 8000)
            track = Track(
                "local:track:1",
                "Tone",
                (),
                None,
                1,
                "local:source",
                str(path),
                "audio/wav",
                location=str(path),
            )
            controller = PlaybackController()
            errors: list[str] = []
            controller.error_occurred.connect(errors.append)
            loop = QEventLoop()
            controller.player.mediaStatusChanged.connect(
                lambda status: loop.quit()
                if status
                in (
                    QMediaPlayer.MediaStatus.LoadedMedia,
                    QMediaPlayer.MediaStatus.BufferingMedia,
                    QMediaPlayer.MediaStatus.BufferedMedia,
                    QMediaPlayer.MediaStatus.InvalidMedia,
                )
                else None
            )
            QTimer.singleShot(2500, loop.quit)

            controller.play_queue((track,))
            loop.exec()
            self.app.processEvents()

            self.assertEqual(controller.current_track, track)
            self.assertTrue(controller.player.source().isLocalFile())
            self.assertEqual(controller.player.error(), QMediaPlayer.Error.NoError)
            self.assertEqual(errors, [])
            controller.player.stop()

    def test_remote_queue_requests_download_and_supports_next_previous(self) -> None:
        controller = PlaybackController()
        first = Track(
            "remote:1", "First", (), None, 1, "jellyfin", "remote-1", "audio/flac"
        )
        second = Track(
            "remote:2", "Second", (), None, 1, "jellyfin", "remote-2", "audio/flac"
        )
        requested: list[Track] = []
        controller.track_requested.connect(requested.append)

        controller.play_queue((first, second))
        controller.next_track()
        controller.previous_track()

        self.assertEqual(requested, [first, second, first])
        self.assertEqual(controller.current_track, first)


if __name__ == "__main__":
    unittest.main()

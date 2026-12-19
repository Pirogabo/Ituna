from __future__ import annotations

import tempfile
import threading
import unittest
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer, QUrl
from PySide6.QtMultimedia import QMediaPlayer

from ituna.domain.models import Track
from ituna.media.player import PlaybackController
from ituna.media.streaming import JellyfinStreamProxy, PlaybackStreamCache
from ituna.sources.jellyfin.adapter import JellyfinSource
from ituna.sources.jellyfin.client import (
    JellyfinClient,
    JellyfinSession,
    PublicServerInfo,
)


class _WavStreamingHandler(BaseHTTPRequestHandler):
    payload = b""

    def do_GET(self) -> None:
        self._respond(include_body=True)

    def do_HEAD(self) -> None:
        self._respond(include_body=False)

    def _respond(self, *, include_body: bool) -> None:
        start = 0
        end = len(self.payload) - 1
        status = 200
        requested_range = self.headers.get("Range")
        if requested_range:
            first, last = requested_range.removeprefix("bytes=").split("-", 1)
            start = int(first or 0)
            end = int(last) if last else end
            status = 206
        body = self.payload[start : end + 1]
        self.send_response(status)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header(
                "Content-Range", f"bytes {start}-{end}/{len(self.payload)}"
            )
        self.end_headers()
        if include_body:
            self.wfile.write(body)

    def log_message(self, _format: str, *_args: object) -> None:
        return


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

    def test_remote_queue_requests_stream_resolution_and_supports_navigation(self) -> None:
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

    def test_qt_multimedia_loads_audio_through_the_jellyfin_stream_proxy(self) -> None:
        if not QMediaPlayer().isAvailable():
            self.skipTest("Qt Multimedia backend is unavailable")
        with TemporaryDirectory() as temporary:
            wav_path = Path(temporary) / "stream.wav"
            with wave.open(str(wav_path), "wb") as audio_file:
                audio_file.setnchannels(1)
                audio_file.setsampwidth(2)
                audio_file.setframerate(8000)
                audio_file.writeframes(b"\x00\x00" * 8000)
            _WavStreamingHandler.payload = wav_path.read_bytes()
            server = ThreadingHTTPServer(("127.0.0.1", 0), _WavStreamingHandler)
            server_thread = threading.Thread(target=server.serve_forever, daemon=True)
            server_thread.start()
            self.addCleanup(server_thread.join)
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

            session = JellyfinSession(
                "user",
                "name",
                PublicServerInfo("Test", "server", "10.10"),
                "token",
            )
            source = JellyfinSource(
                JellyfinClient(f"http://127.0.0.1:{server.server_port}"),
                session,
                Path(temporary) / "cache",
            )
            track = Track(
                "remote:stream",
                "Stream",
                (),
                None,
                1,
                source.source_id,
                "audio-item",
                "audio/wav",
                format="wav",
            )
            proxy = JellyfinStreamProxy(PlaybackStreamCache(0))
            self.addCleanup(proxy.close)
            controller = PlaybackController()
            errors: list[str] = []
            controller.error_occurred.connect(errors.append)
            controller.track_requested.connect(
                lambda current: controller.play_stream_url(
                    current.id, proxy.url_for(source, current)
                )
            )
            loop = QEventLoop()
            controller.player.mediaStatusChanged.connect(
                lambda status: loop.quit()
                if status
                in (
                    QMediaPlayer.MediaStatus.LoadedMedia,
                    QMediaPlayer.MediaStatus.BufferedMedia,
                    QMediaPlayer.MediaStatus.InvalidMedia,
                )
                else None
            )
            QTimer.singleShot(4000, loop.quit)

            controller.play_queue((track,))
            loop.exec()
            self.app.processEvents()

            self.assertEqual(controller.current_track, track)
            self.assertEqual(controller.player.error(), QMediaPlayer.Error.NoError)
            self.assertEqual(errors, [])
            self.assertEqual(
                urlsplit(controller.player.source().toString()).hostname,
                "127.0.0.1",
            )
            self.assertFalse(source.cached_track_path(track).exists())
            controller.player.stop()


if __name__ == "__main__":
    unittest.main()

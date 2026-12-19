from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from unittest.mock import patch

from PySide6.QtCore import Qt

from ituna.domain.models import Track
from ituna.media.streaming import JellyfinStreamProxy, PlaybackStreamCache
from ituna.sources.jellyfin.adapter import JellyfinSource
from ituna.sources.jellyfin.client import (
    JellyfinClient,
    JellyfinError,
    JellyfinSession,
    PublicServerInfo,
)


class _AudioHandler(BaseHTTPRequestHandler):
    requests_seen: list[tuple[str | None, str | None]] = []
    audio = b"0123456789"

    def do_GET(self) -> None:
        self.__class__.requests_seen.append(
            (self.headers.get("Authorization"), self.headers.get("Range"))
        )
        requested_range = self.headers.get("Range")
        if requested_range:
            start_text, end_text = requested_range.removeprefix("bytes=").split("-", 1)
            start = int(start_text or 0)
            end = int(end_text) if end_text else len(self.audio) - 1
            body = self.audio[start : end + 1]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(self.audio)}")
        else:
            body = self.audio
            self.send_response(200)
        self.send_header("Content-Type", "audio/flac")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format: str, *_args: object) -> None:
        return


class JellyfinStreamingIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _AudioHandler.requests_seen = []
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _AudioHandler)
        cls.server_thread = threading.Thread(
            target=cls.server.serve_forever, daemon=True
        )
        cls.server_thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.server_thread.join()

    def setUp(self) -> None:
        _AudioHandler.requests_seen.clear()

    def test_loopback_proxy_streams_with_range_and_keeps_token_upstream_only(self) -> None:
        with TemporaryDirectory() as temporary:
            session = JellyfinSession(
                "user",
                "name",
                PublicServerInfo("Test", "server", "10.10"),
                "secret-token",
            )
            source = JellyfinSource(
                JellyfinClient(
                    f"http://127.0.0.1:{self.server.server_port}"
                ),
                session,
                Path(temporary),
            )
            track = Track(
                "track:one",
                "Song",
                (),
                None,
                1,
                source.source_id,
                "song-1",
                "audio/flac",
                format="flac",
            )
            proxy = JellyfinStreamProxy(PlaybackStreamCache(1024))
            self.addCleanup(proxy.close)
            local_url = proxy.url_for(source, track)

            with urlopen(
                Request(local_url, headers={"Range": "bytes=2-5"})
            ) as response:
                self.assertEqual(response.status, 206)
                self.assertEqual(response.read(), b"2345")
                self.assertEqual(
                    response.headers.get("Content-Range"), "bytes 2-5/10"
                )

            upstream_auth, upstream_range = _AudioHandler.requests_seen[-1]
            self.assertIn('Token="secret-token"', upstream_auth or "")
            self.assertEqual(upstream_range, "bytes=2-5")
            self.assertNotIn("secret-token", local_url)
            self.assertTrue(local_url.startswith("http://127.0.0.1:"))
            self.assertFalse(source.cached_track_path(track).exists())

    def test_stream_cache_is_temporary_bounded_and_can_be_disabled(self) -> None:
        with TemporaryDirectory() as temporary:
            session = JellyfinSession(
                "user",
                "name",
                PublicServerInfo("Test", "server", "10.10"),
                "secret-token",
            )
            source = JellyfinSource(
                JellyfinClient(
                    f"http://127.0.0.1:{self.server.server_port}"
                ),
                session,
                Path(temporary),
            )
            track = Track(
                "track:one",
                "Song",
                (),
                None,
                1,
                source.source_id,
                "song-1",
                "audio/flac",
                format="flac",
            )
            cache = PlaybackStreamCache(10)
            proxy = JellyfinStreamProxy(cache)
            self.addCleanup(proxy.close)

            with urlopen(proxy.url_for(source, track)) as response:
                self.assertEqual(response.read(), _AudioHandler.audio)

            cached = source.cached_track_path(track)
            deadline = time.monotonic() + 1
            while not cached.exists() and time.monotonic() < deadline:
                time.sleep(0.005)
            self.assertEqual(cached.read_bytes(), _AudioHandler.audio)
            cache.set_limit(5)
            self.assertFalse(cached.exists())

            cache.set_limit(0)
            with urlopen(proxy.url_for(source, track)) as response:
                self.assertEqual(response.read(), _AudioHandler.audio)
            self.assertFalse(cached.exists())

    def test_upstream_errors_are_reported_without_hiding_http_failure(self) -> None:
        with TemporaryDirectory() as temporary:
            session = JellyfinSession(
                "user",
                "name",
                PublicServerInfo("Test", "server", "10.10"),
                "token",
            )
            source = JellyfinSource(
                JellyfinClient(
                    f"http://127.0.0.1:{self.server.server_port}"
                ),
                session,
                Path(temporary),
            )
            track = Track(
                "track:error",
                "Song",
                (),
                None,
                1,
                source.source_id,
                "song-error",
                "audio/flac",
                format="flac",
            )
            proxy = JellyfinStreamProxy(PlaybackStreamCache(0))
            self.addCleanup(proxy.close)
            reported = threading.Event()
            failures: list[str] = []
            proxy.stream_failed.connect(
                lambda message: (failures.append(message), reported.set()),
                Qt.ConnectionType.DirectConnection,
            )

            with patch.object(
                source,
                "open_audio_stream",
                side_effect=JellyfinError(
                    "HTTP 403: reverse proxy rejected request",
                    status_code=403,
                ),
            ):
                with self.assertRaises(HTTPError) as response:
                    urlopen(proxy.url_for(source, track))
                response.exception.close()

            self.assertEqual(response.exception.code, 502)
            self.assertTrue(reported.wait(1))
            self.assertEqual(
                failures,
                ["HTTP 403: reverse proxy rejected request"],
            )


if __name__ == "__main__":
    unittest.main()

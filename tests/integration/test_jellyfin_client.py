from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from ituna.sources.jellyfin.adapter import JellyfinSource
from ituna.sources.jellyfin.client import (
    JellyfinClient,
    JellyfinError,
    JellyfinSession,
    PublicServerInfo,
)


def _audio_item(item_id: str, title: str) -> dict[str, object]:
    return {
        "Id": item_id,
        "Name": title,
        "Type": "Audio",
        "Album": "Example Album",
        "AlbumId": "album-1",
        "AlbumArtist": "Album Artist",
        "AlbumArtists": [{"Name": "Album Artist", "Id": "artist-album"}],
        "ArtistItems": [{"Name": "Song Artist", "Id": "artist-song"}],
        "ProductionYear": 2022,
        "RunTimeTicks": 1_800_000_000,
        "Genres": ["Rock"],
        "AlbumPrimaryImageTag": "image-tag",
        "MediaSources": [
            {
                "Size": 4096,
                "Container": "flac",
                "Bitrate": 900000,
                "MediaStreams": [
                    {"Type": "Audio", "Codec": "flac", "BitRate": 900000}
                ],
            }
        ],
    }


_AUDIO_ITEMS = [_audio_item("song-1", "First Song"), _audio_item("song-2", "Second Song")]


class _JellyfinHandler(BaseHTTPRequestHandler):
    requests_seen: list[tuple[str, dict[str, str], dict[str, str]]] = []
    reject_login = False
    login_status = 401
    login_message = "Invalid username or password"
    redirect_public = False
    base_path = ""
    response_headers: dict[str, str] = {}
    download_status = 200
    download_message = "Access denied"
    download_body = b"downloaded media"

    def do_GET(self) -> None:
        self.__class__.requests_seen.append((self.path, {}, dict(self.headers)))
        if self.__class__.redirect_public:
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
            self.end_headers()
            return
        parsed = urlsplit(self.path)
        query = parse_qs(parsed.query)
        path = self._api_path(parsed.path)
        if path == "/System/Info/Public":
            self._respond(
                200,
                {"ServerName": "Test Jellyfin", "Id": "server-1", "Version": "10.10.0"},
            )
        elif path == "/UserViews":
            self._respond(
                200,
                {
                    "Items": [
                        {
                            "Id": "music-library",
                            "Name": "Music",
                            "CollectionType": "music",
                        },
                        {
                            "Id": "movies-library",
                            "Name": "Movies",
                            "CollectionType": "movies",
                        },
                    ],
                    "TotalRecordCount": 2,
                },
            )
        elif path == "/Items" and query.get("includeItemTypes") == ["Audio"]:
            start = int(query.get("startIndex", ["0"])[0])
            limit = int(query.get("limit", ["200"])[0])
            self._respond(
                200,
                {
                    "Items": _AUDIO_ITEMS[start : start + limit],
                    "TotalRecordCount": len(_AUDIO_ITEMS),
                },
            )
        elif path == "/Items" and query.get("includeItemTypes") == ["Playlist"]:
            self._respond(
                200,
                {
                    "Items": [{"Id": "playlist-1", "Name": "Road Mix", "Type": "Playlist"}],
                    "TotalRecordCount": 1,
                },
            )
        elif path == "/Playlists/playlist-1/Items":
            self._respond(200, {"Items": [_AUDIO_ITEMS[0]], "TotalRecordCount": 1})
        elif path == "/Items/album-1/Images/Primary":
            self._respond_bytes(200, b"\x89PNG\r\n\x1a\nartwork", "image/png")
        elif path == "/Items/song-1/Download":
            if self.__class__.download_status == 200:
                self._respond_bytes(
                    200,
                    self.__class__.download_body,
                    "audio/flac",
                )
            else:
                self._respond(
                    self.__class__.download_status,
                    {"Message": self.__class__.download_message},
                )
        elif path == "/Audio/song-1/stream":
            audio = b"0123456789"
            requested_range = self.headers.get("Range")
            if requested_range:
                first, last = requested_range.removeprefix("bytes=").split("-", 1)
                start = int(first or 0)
                end = int(last) if last else len(audio) - 1
                chunk = audio[start : end + 1]
                self.send_response(206)
                self.send_header("Content-Type", "audio/flac")
                self.send_header("Content-Length", str(len(chunk)))
                self.send_header(
                    "Content-Range", f"bytes {start}-{start + len(chunk) - 1}/{len(audio)}"
                )
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()
                self.wfile.write(chunk)
            else:
                self.send_response(200)
                self.send_header("Content-Type", "audio/flac")
                self.send_header("Content-Length", str(len(audio)))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()
                self.wfile.write(audio)
        else:
            self._respond(404, {"Message": "Not found"})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        self.__class__.requests_seen.append((self.path, body, dict(self.headers)))
        if self.__class__.reject_login:
            self._respond(
                self.__class__.login_status,
                {"Message": self.__class__.login_message},
            )
            return
        self._respond(
            200,
            {
                "AccessToken": "test-token",
                "User": {"Id": "user-1", "Name": body["Username"]},
            },
        )

    def _respond(self, status: int, payload: dict[str, object]) -> None:
        encoded = json.dumps(payload).encode("utf-8")
        self._respond_bytes(status, encoded, "application/json")

    def _respond_bytes(self, status: int, payload: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        for name, value in self.__class__.response_headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(payload)

    def _api_path(self, path: str) -> str:
        base_path = self.__class__.base_path
        if base_path and path.startswith(f"{base_path}/"):
            return path[len(base_path) :]
        return path

    def log_message(self, _format: str, *_args: object) -> None:
        return


class JellyfinClientIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _JellyfinHandler.requests_seen = []
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _JellyfinHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.server_url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self) -> None:
        _JellyfinHandler.requests_seen.clear()
        _JellyfinHandler.reject_login = False
        _JellyfinHandler.login_status = 401
        _JellyfinHandler.login_message = "Invalid username or password"
        _JellyfinHandler.redirect_public = False
        _JellyfinHandler.base_path = ""
        _JellyfinHandler.response_headers = {}
        _JellyfinHandler.download_status = 200
        _JellyfinHandler.download_message = "Access denied"
        _JellyfinHandler.download_body = b"downloaded media"

    def test_authenticates_using_documented_endpoints_and_returns_session(self) -> None:
        session = JellyfinClient(self.server_url).authenticate("alice", "secret")

        self.assertEqual(session.username, "alice")
        self.assertEqual(session.user_id, "user-1")
        self.assertEqual(session.server.server_id, "server-1")
        self.assertEqual(
            [request[0] for request in _JellyfinHandler.requests_seen],
            ["/System/Info/Public", "/Users/AuthenticateByName"],
        )
        login_request = _JellyfinHandler.requests_seen[1]
        self.assertEqual(login_request[1], {"Username": "alice", "Pw": "secret"})
        self.assertIn("Authorization", login_request[2])
        self.assertTrue(login_request[2]["Authorization"].startswith("MediaBrowser "))
        request_headers = {
            key.casefold(): value for key, value in login_request[2].items()
        }
        self.assertEqual(
            request_headers.get("content-type"), "application/json"
        )
        self.assertEqual(request_headers.get("accept"), "application/json")
        self.assertIn(
            f'DeviceId="{session.device_id}"',
            request_headers["authorization"],
        )
        self.assertNotEqual(session.device_id, "ituna-linux")
        self.assertNotIn("secret", repr(session))

    def test_authentication_handles_http_400_and_logs_only_redacted_message(self) -> None:
        _JellyfinHandler.reject_login = True
        _JellyfinHandler.login_status = 400
        _JellyfinHandler.login_message = (
            "Bad request for ab; Pw=top-secret-password; "
            "Token=private-token-value"
        )

        with self.assertLogs("ituna.sources.jellyfin.client", level="WARNING") as logs:
            with self.assertRaises(JellyfinError) as raised:
                JellyfinClient(self.server_url).authenticate(
                    "ab", "top-secret-password"
                )

        error = raised.exception
        self.assertEqual(error.status_code, 400)
        self.assertIn("Bad request", error.server_message or "")
        self.assertIn("HTTP 400", str(error))
        combined_log = "\n".join(logs.output)
        self.assertIn("HTTP 400", combined_log)
        for secret in ("ab", "top-secret-password", "private-token-value"):
            self.assertNotIn(secret, combined_log)
            self.assertNotIn(secret, str(error))

    def test_authentication_preserves_normalized_server_subpath(self) -> None:
        _JellyfinHandler.base_path = "/proxy/library"
        session = JellyfinClient(
            f"{self.server_url}/proxy//library///"
        ).authenticate("alice", "secret")

        self.assertEqual(session.username, "alice")
        self.assertEqual(
            [urlsplit(request[0]).path for request in _JellyfinHandler.requests_seen],
            [
                "/proxy/library/System/Info/Public",
                "/proxy/library/Users/AuthenticateByName",
            ],
        )

    def test_rejects_invalid_login_without_exposing_server_response(self) -> None:
        _JellyfinHandler.reject_login = True

        with self.assertRaises(JellyfinError) as raised:
            JellyfinClient(self.server_url).authenticate("alice", "wrong")

        self.assertEqual(raised.exception.status_code, 401)
        self.assertNotIn("wrong", str(raised.exception))

    def test_explains_browser_signature_403_as_probable_proxy_block(self) -> None:
        _JellyfinHandler.reject_login = True
        _JellyfinHandler.login_status = 403
        _JellyfinHandler.login_message = (
            "The site owner has blocked access based on your browser's signature."
        )

        with self.assertRaises(JellyfinError) as raised:
            JellyfinClient(self.server_url).authenticate("alice", "secret")

        self.assertEqual(raised.exception.status_code, 403)
        self.assertEqual(
            raised.exception.response_source, "probable reverse proxy/WAF"
        )
        self.assertIn("proxy inverso", str(raised.exception))
        self.assertIn("no intentará eludir", str(raised.exception))
        self.assertNotIn("secret", str(raised.exception))

    def test_identifies_cloudflare_using_response_headers(self) -> None:
        _JellyfinHandler.reject_login = True
        _JellyfinHandler.login_status = 403
        _JellyfinHandler.response_headers = {
            "Server": "cloudflare",
            "CF-Ray": "fixture",
        }

        with self.assertRaises(JellyfinError) as raised:
            JellyfinClient(self.server_url).authenticate("alice", "secret")

        self.assertEqual(raised.exception.response_source, "Cloudflare/WAF")
        self.assertNotIn("fixture", str(raised.exception))

    def test_rejects_server_urls_with_embedded_credentials(self) -> None:
        with self.assertRaises(ValueError):
            JellyfinClient("https://alice:secret@example.invalid")

    def test_does_not_follow_redirects_while_authenticating(self) -> None:
        _JellyfinHandler.redirect_public = True

        with self.assertRaises(JellyfinError) as raised:
            JellyfinClient(self.server_url).authenticate("alice", "secret")

        self.assertEqual(raised.exception.status_code, 302)
        self.assertEqual(
            [request[0] for request in _JellyfinHandler.requests_seen],
            ["/System/Info/Public"],
        )

    def test_scans_music_views_metadata_and_playlists(self) -> None:
        session = JellyfinSession(
            "user-1",
            "alice",
            PublicServerInfo("Test Jellyfin", "server-1", "10.10.0"),
            "access-token",
        )
        with TemporaryDirectory() as temporary:
            source = JellyfinSource(
                JellyfinClient(self.server_url), session, Path(temporary)
            )
            snapshot = source.scan()

            self.assertEqual([library.name for library in snapshot.libraries], ["Music"])
            self.assertEqual(len(snapshot.tracks), 2)
            first = snapshot.tracks[0]
            self.assertEqual(first.title, "First Song")
            self.assertEqual(first.duration_seconds, 180)
            self.assertEqual(first.codec, "flac")
            self.assertEqual(first.bitrate_bps, 900000)
            self.assertEqual(first.size_bytes, 4096)
            self.assertEqual(first.genre, "Rock")
            self.assertEqual(len(snapshot.albums), 1)
            self.assertEqual(len(snapshot.artists), 2)
            self.assertEqual(snapshot.playlists[0].name, "Road Mix")
            self.assertEqual(snapshot.playlists[0].track_ids, (first.id,))
            item_requests = [
                request
                for request in _JellyfinHandler.requests_seen
                if urlsplit(request[0]).path.startswith(
                    ("/Items", "/UserViews", "/Playlists")
                )
            ]
            self.assertTrue(item_requests)
            self.assertTrue(
                all(
                    'Token="access-token"' in request[2].get("Authorization", "")
                    for request in item_requests
                )
            )
            self.assertTrue(
                all("access-token" not in request[0] for request in item_requests)
            )

    def test_paginates_items_and_downloads_artwork_and_media(self) -> None:
        session = JellyfinSession(
            "user-1",
            "alice",
            PublicServerInfo("Test Jellyfin", "server-1", "10.10.0"),
            "access-token",
        )
        client = JellyfinClient(self.server_url)
        items = list(
            client.iter_items(
                session=session,
                query={
                    "userId": session.user_id,
                    "includeItemTypes": "Audio",
                    "recursive": True,
                },
                page_size=1,
            )
        )
        self.assertEqual([item["Id"] for item in items], ["song-1", "song-2"])

        with TemporaryDirectory() as temporary:
            source = JellyfinSource(client, session, Path(temporary))
            snapshot = source.scan()
            image = source.artwork("album-1")
            self.assertTrue(image and image.startswith(b"\x89PNG"))
            destination = Path(temporary) / "track.flac"
            source.download_track(snapshot.tracks[0], destination)
            self.assertEqual(destination.read_bytes(), b"downloaded media")

    def test_audio_stream_uses_authenticated_api_and_supports_byte_ranges(self) -> None:
        session = JellyfinSession(
            "user-1",
            "alice",
            PublicServerInfo("Test Jellyfin", "server-1", "10.10.0"),
            "access-token",
        )
        client = JellyfinClient(self.server_url)

        with client.open_audio_stream(
            "song-1", session=session, byte_range="bytes=2-5"
        ) as response:
            self.assertEqual(response.getcode(), 206)
            self.assertEqual(response.read(), b"2345")
            self.assertEqual(
                response.headers.get("Content-Range"), "bytes 2-5/10"
            )

        stream_request = _JellyfinHandler.requests_seen[-1]
        self.assertEqual(
            urlsplit(stream_request[0]).path, "/Audio/song-1/stream"
        )
        self.assertIn("static=true", urlsplit(stream_request[0]).query)
        self.assertEqual(stream_request[2].get("Range"), "bytes=2-5")
        self.assertIn(
            'Token="access-token"',
            stream_request[2].get("Authorization", ""),
        )
        self.assertNotIn("access-token", stream_request[0])

    def test_permanent_download_reports_progress_and_uses_authenticated_api(self) -> None:
        session = JellyfinSession(
            "user-1",
            "alice",
            PublicServerInfo("Test Jellyfin", "server-1", "10.10.0"),
            "access-token",
        )
        progress: list[tuple[int, int | None]] = []
        with TemporaryDirectory() as temporary:
            destination = Path(temporary) / "song.flac"
            JellyfinClient(self.server_url).download_item(
                "song-1",
                destination,
                session=session,
                progress=lambda received, total: progress.append((received, total)),
            )
            self.assertEqual(destination.read_bytes(), b"downloaded media")

        self.assertEqual(progress, [(0, 16), (16, 16)])
        request = _JellyfinHandler.requests_seen[-1]
        self.assertEqual(urlsplit(request[0]).path, "/Items/song-1/Download")
        self.assertIn('Token="access-token"', request[2]["Authorization"])
        self.assertNotIn("access-token", request[0])

    def test_download_403_identifies_proxy_waf_without_client_impersonation(self) -> None:
        _JellyfinHandler.download_status = 403
        _JellyfinHandler.download_message = (
            "The site owner has blocked access based on your browser's signature."
        )
        _JellyfinHandler.response_headers = {
            "Server": "cloudflare",
            "CF-Ray": "fixture",
        }
        session = JellyfinSession(
            "user-1",
            "alice",
            PublicServerInfo("Test Jellyfin", "server-1", "10.10.0"),
            "access-token",
        )

        with TemporaryDirectory() as temporary:
            with self.assertRaises(JellyfinError) as raised:
                JellyfinClient(self.server_url).download_item(
                    "song-1",
                    Path(temporary) / "song.flac",
                    session=session,
                )

        self.assertEqual(raised.exception.status_code, 403)
        self.assertEqual(raised.exception.response_source, "Cloudflare/WAF")
        self.assertIn("proxy inverso", str(raised.exception))
        self.assertIn("no intentará eludir", str(raised.exception))
        self.assertNotIn("access-token", str(raised.exception))


if __name__ == "__main__":
    unittest.main()


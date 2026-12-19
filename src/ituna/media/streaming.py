from __future__ import annotations

from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import logging
import re
import secrets
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, Signal

from ituna.domain.models import Track
from ituna.sources.jellyfin.adapter import JellyfinSource
from ituna.sources.jellyfin.client import JellyfinError

_LOGGER = logging.getLogger(__name__)
_RANGE_PATTERN = re.compile(r"bytes=(?:\d+-\d*|-\d+)\Z")
_MAX_ROUTES = 512
_STREAM_CHUNK_SIZE = 64 * 1024


class PlaybackStreamCache:
    def __init__(self, maximum_bytes: int) -> None:
        if maximum_bytes < 0:
            raise ValueError("Cache limit cannot be negative")
        self._maximum_bytes = maximum_bytes
        self._lock = threading.Lock()
        self._directories: set[Path] = set()

    @property
    def maximum_bytes(self) -> int:
        with self._lock:
            return self._maximum_bytes

    def set_limit(self, maximum_bytes: int) -> None:
        if maximum_bytes < 0:
            raise ValueError("Cache limit cannot be negative")
        with self._lock:
            self._maximum_bytes = maximum_bytes
            for directory in self._directories:
                self._trim(directory, maximum_bytes)

    def register_directory(self, directory: Path) -> None:
        with self._lock:
            self._directories.add(directory)
            self._trim(directory, self._maximum_bytes)

    def store_stream(
        self,
        cache_path: Path,
        temporary_path: Path,
        stream_size: int,
    ) -> bool:
        with self._lock:
            maximum_bytes = self._maximum_bytes
            self._directories.add(cache_path.parent)
            self._trim(cache_path.parent, maximum_bytes, keep=cache_path)
            if maximum_bytes == 0 or stream_size > maximum_bytes:
                temporary_path.unlink(missing_ok=True)
                return False
            try:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                cached_files = self._cache_files(cache_path.parent, keep=cache_path)
                total_size = sum(path.stat().st_size for path in cached_files)
                for path in sorted(
                    cached_files, key=lambda item: item.stat().st_mtime
                ):
                    if total_size + stream_size <= maximum_bytes:
                        break
                    size = path.stat().st_size
                    path.unlink()
                    total_size -= size
                if total_size + stream_size > maximum_bytes:
                    temporary_path.unlink(missing_ok=True)
                    return False
                temporary_path.replace(cache_path)
                return True
            except OSError:
                temporary_path.unlink(missing_ok=True)
                raise

    @staticmethod
    def _cache_files(directory: Path, *, keep: Path | None = None) -> list[Path]:
        try:
            return [
                path
                for path in directory.iterdir()
                if path.is_file()
                and path != keep
                and not path.name.endswith(".part")
            ]
        except FileNotFoundError:
            return []

    @classmethod
    def _trim(
        cls, directory: Path, maximum_bytes: int, *, keep: Path | None = None
    ) -> None:
        files = cls._cache_files(directory, keep=keep)
        total_size = sum(path.stat().st_size for path in files)
        for path in sorted(files, key=lambda item: item.stat().st_mtime):
            if total_size <= maximum_bytes:
                return
            size = path.stat().st_size
            path.unlink()
            total_size -= size


class JellyfinStreamProxy(QObject):
    stream_failed = Signal(str)

    def __init__(
        self, cache: PlaybackStreamCache, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self.cache = cache
        self._lock = threading.Lock()
        self._routes: OrderedDict[str, tuple[JellyfinSource, Track]] = OrderedDict()
        self._route_by_track: dict[tuple[str, str], str] = {}
        self._stopping = False

        proxy = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def do_HEAD(self) -> None:
                self._serve_audio(include_body=False)

            def do_GET(self) -> None:
                self._serve_audio(include_body=True)

            def _serve_audio(self, *, include_body: bool) -> None:
                token = urlsplit(self.path).path.removeprefix("/")
                route = proxy._get_route(token)
                if route is None:
                    self.send_error(404)
                    return
                source, track = route
                byte_range = self.headers.get("Range")
                if byte_range is not None and not _RANGE_PATTERN.fullmatch(byte_range):
                    self.send_error(416)
                    return

                temporary_path: Path | None = None
                temporary_file = None
                stream_size = 0
                should_cache = (
                    include_body
                    and byte_range is None
                    and proxy.cache.maximum_bytes > 0
                )
                cache_path = source.cached_track_path(track)
                try:
                    response = source.open_audio_stream(
                        track, byte_range=byte_range
                    )
                except (JellyfinError, OSError, ValueError) as error:
                    _LOGGER.warning("Unable to open a Jellyfin playback stream")
                    proxy.stream_failed.emit(str(error))
                    self.send_error(502, "No se pudo abrir la transmisión de Jellyfin.")
                    return

                try:
                    status = response.getcode()
                    self.send_response(status)
                    for header in (
                        "Content-Type",
                        "Content-Length",
                        "Content-Range",
                        "Accept-Ranges",
                        "ETag",
                        "Last-Modified",
                    ):
                        value = response.headers.get(header)
                        if value is not None:
                            self.send_header(header, value)
                    self.send_header("Connection", "close")
                    self.end_headers()
                    if not include_body or status not in (200, 206):
                        return

                    if should_cache and status == 200:
                        try:
                            cache_path.parent.mkdir(parents=True, exist_ok=True)
                            temporary_file = tempfile.NamedTemporaryFile(
                                mode="wb",
                                prefix=f".{cache_path.name}.",
                                suffix=".part",
                                dir=cache_path.parent,
                                delete=False,
                            )
                            temporary_path = Path(temporary_file.name)
                        except OSError:
                            _LOGGER.warning("Unable to create a temporary playback cache file")
                            should_cache = False

                    while chunk := response.read(_STREAM_CHUNK_SIZE):
                        self.wfile.write(chunk)
                        if should_cache and temporary_file is not None:
                            stream_size += len(chunk)
                            if stream_size <= proxy.cache.maximum_bytes:
                                temporary_file.write(chunk)
                            else:
                                temporary_file.close()
                                temporary_file = None
                                should_cache = False
                                if temporary_path is not None:
                                    temporary_path.unlink(missing_ok=True)
                                    temporary_path = None
                    if temporary_file is not None:
                        temporary_file.close()
                        temporary_file = None
                    if should_cache and temporary_path is not None:
                        proxy.cache.store_stream(
                            cache_path,
                            temporary_path,
                            stream_size,
                        )
                        temporary_path = None
                except (BrokenPipeError, ConnectionResetError, OSError):
                    if temporary_file is not None:
                        temporary_file.close()
                        temporary_file = None
                finally:
                    response.close()
                    if temporary_file is not None:
                        temporary_file.close()
                    if temporary_path is not None:
                        temporary_path.unlink(missing_ok=True)
                    self.close_connection = True

            def log_message(self, _format: str, *_args: object) -> None:
                return

        class LoopbackHTTPServer(ThreadingHTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self._server = LoopbackHTTPServer(("127.0.0.1", 0), Handler)
        self._server_thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.1},
            name="ituna-jellyfin-stream-proxy",
            daemon=True,
        )
        self._server_thread.start()

    def url_for(self, source: JellyfinSource, track: Track) -> str:
        if track.source_id != source.source_id:
            raise ValueError("Track belongs to a different Jellyfin source")
        key = (source.source_id, track.source_item_id)
        with self._lock:
            token = self._route_by_track.get(key)
            if token is None:
                token = secrets.token_urlsafe(32)
                self._route_by_track[key] = token
                self._routes[token] = (source, track)
            self._routes.move_to_end(token)
            while len(self._routes) > _MAX_ROUTES:
                expired, _route = self._routes.popitem(last=False)
                for route_key, route_token in tuple(self._route_by_track.items()):
                    if route_token == expired:
                        del self._route_by_track[route_key]
                        break
        return f"http://127.0.0.1:{self._server.server_port}/{token}"

    def _get_route(self, token: str) -> tuple[JellyfinSource, Track] | None:
        with self._lock:
            route = self._routes.get(token)
            if route is not None:
                self._routes.move_to_end(token)
            return route

    def close(self) -> None:
        with self._lock:
            if self._stopping:
                return
            self._stopping = True
            self._routes.clear()
            self._route_by_track.clear()

        def shutdown() -> None:
            self._server.shutdown()
            self._server.server_close()

        threading.Thread(
            target=shutdown,
            name="ituna-stream-proxy-shutdown",
            daemon=True,
        ).start()

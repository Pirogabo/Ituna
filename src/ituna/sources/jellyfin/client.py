from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import CancelledError
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.response import addinfourl

from ituna import __version__


class _RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


_HTTP = build_opener(_RejectRedirects())
_IMAGE_MAX_BYTES = 16 * 1024 * 1024
_ERROR_BODY_MAX_BYTES = 64 * 1024
_LOGGER = logging.getLogger(__name__)


class JellyfinError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        server_message: str | None = None,
        response_source: str | None = None,
        kind: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.server_message = server_message
        self.response_source = response_source
        self.kind = kind


@dataclass(frozen=True, slots=True)
class PublicServerInfo:
    server_name: str | None
    server_id: str
    version: str


@dataclass(frozen=True, slots=True)
class JellyfinSession:
    user_id: str
    username: str
    server: PublicServerInfo
    access_token: str = field(repr=False)
    device_id: str = field(default="ituna-linux", repr=False)


class JellyfinClient:
    source_id = "jellyfin"

    def __init__(
        self,
        server_url: str,
        *,
        timeout: float = 8.0,
        device_id: str | None = None,
    ) -> None:
        self.server_url = self._normalize_server_url(server_url)
        if timeout <= 0:
            raise ValueError("Timeout must be positive")
        self.timeout = timeout
        self.device_id = device_id or uuid.uuid4().hex

    @staticmethod
    def _normalize_server_url(server_url: str) -> str:
        parsed = urlsplit(server_url.strip())
        try:
            parsed.port
        except ValueError as error:
            raise ValueError("Enter a server URL with a valid port") from error
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Enter a server URL using http:// or https://")
        base_path = "/" + "/".join(
            segment for segment in parsed.path.split("/") if segment
        )
        return urlunsplit((parsed.scheme, parsed.netloc, base_path.rstrip("/"), "", ""))

    def test_connection(
        self, *, cancelled: Callable[[], bool] | None = None
    ) -> PublicServerInfo:
        payload = self._request(
            "GET", "/System/Info/Public", cancelled=cancelled
        )
        if not isinstance(payload, dict):
            raise JellyfinError("Jellyfin returned an invalid server response")
        server_id = payload.get("Id")
        version = payload.get("Version")
        server_name = payload.get("ServerName")
        if not isinstance(server_id, str) or not server_id:
            raise JellyfinError("Jellyfin response is missing its server ID")
        if not isinstance(version, str) or not version:
            raise JellyfinError("Jellyfin response is missing its version")
        if server_name is not None and not isinstance(server_name, str):
            raise JellyfinError("Jellyfin returned an invalid server name")
        return PublicServerInfo(server_name, server_id, version)

    def authenticate(
        self,
        username: str,
        password: str,
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> JellyfinSession:
        if not username.strip() or not password:
            raise ValueError("Username and password are required")
        if cancelled is not None and cancelled():
            raise CancelledError()
        server = self.test_connection(cancelled=cancelled)
        payload = self._request(
            "POST",
            "/Users/AuthenticateByName",
            body={"Username": username, "Pw": password},
            cancelled=cancelled,
        )
        if not isinstance(payload, dict):
            raise JellyfinError("Jellyfin returned an invalid authentication response")
        access_token = payload.get("AccessToken")
        user = payload.get("User")
        if not isinstance(access_token, str) or not access_token:
            raise JellyfinError("Jellyfin authentication response has no access token")
        if not isinstance(user, dict):
            raise JellyfinError("Jellyfin authentication response has no user")
        user_id = user.get("Id")
        authenticated_name = user.get("Name")
        if not isinstance(user_id, str) or not user_id:
            raise JellyfinError("Jellyfin authentication response has no user ID")
        if not isinstance(authenticated_name, str) or not authenticated_name:
            raise JellyfinError("Jellyfin authentication response has no username")
        return JellyfinSession(
            user_id,
            authenticated_name,
            server,
            access_token,
            self.device_id,
        )

    def get_json(
        self,
        path: str,
        *,
        session: JellyfinSession,
        query: dict[str, str | int | bool] | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> Any:
        return self._request_json(
            "GET",
            path,
            query=query,
            token=session.access_token,
            cancelled=cancelled,
        )

    def get_image(
        self,
        item_id: str,
        *,
        session: JellyfinSession,
        max_width: int = 512,
    ) -> bytes:
        if max_width < 1:
            raise ValueError("Image width must be positive")
        path = f"/Items/{quote(item_id, safe='')}/Images/Primary"
        query = urlencode({"maxWidth": max_width})
        return self._request_bytes(
            f"{path}?{query}",
            token=session.access_token,
            max_bytes=_IMAGE_MAX_BYTES,
            sensitive_values=(item_id,),
        )

    def download_item(
        self,
        item_id: str,
        destination: Path,
        *,
        session: JellyfinSession,
        cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int | None], None] | None = None,
    ) -> None:
        if cancelled is not None and cancelled():
            raise CancelledError()
        destination.parent.mkdir(parents=True, exist_ok=True)
        request = self._make_request(
            "GET",
            f"/Items/{quote(item_id, safe='')}/Download",
            token=session.access_token,
            accept="*/*",
        )
        try:
            response = _HTTP.open(request, timeout=self.timeout)
        except HTTPError as error:
            raise self._http_error(
                error,
                "media download",
                sensitive_values=(item_id, session.access_token),
            ) from None
        except (URLError, TimeoutError, OSError) as error:
            raise JellyfinError(
                "Could not download media from Jellyfin",
                kind="network",
            ) from error
        with response:
            content_length = response.headers.get("Content-Length")
            total_bytes = (
                int(content_length)
                if content_length and content_length.isdecimal()
                else None
            )
            if progress is not None:
                progress(0, total_bytes)
            try:
                target = destination.open("wb")
            except OSError as error:
                raise JellyfinError(
                    "Could not write the media download to its destination",
                    kind="storage",
                ) from error
            with target:
                received_bytes = 0
                while True:
                    try:
                        chunk = response.read(256 * 1024)
                    except (URLError, TimeoutError, OSError) as error:
                        raise JellyfinError(
                            "Could not download media from Jellyfin",
                            kind="network",
                        ) from error
                    if not chunk:
                        break
                    if cancelled is not None and cancelled():
                        raise CancelledError()
                    try:
                        target.write(chunk)
                    except OSError as error:
                        raise JellyfinError(
                            "Could not write the media download to its destination",
                            kind="storage",
                        ) from error
                    received_bytes += len(chunk)
                    if progress is not None:
                        progress(received_bytes, total_bytes)

    def open_audio_stream(
        self,
        item_id: str,
        *,
        session: JellyfinSession,
        byte_range: str | None = None,
    ) -> addinfourl:
        if not item_id:
            raise ValueError("Audio item ID is required")
        request = self._make_request(
            "GET",
            f"/Audio/{quote(item_id, safe='')}/stream?static=true",
            token=session.access_token,
            accept="audio/*, application/octet-stream;q=0.9, */*;q=0.8",
            extra_headers={"Range": byte_range} if byte_range else None,
        )
        try:
            return _HTTP.open(request, timeout=self.timeout)
        except HTTPError as error:
            raise self._http_error(
                error,
                "audio stream",
                sensitive_values=(item_id, session.access_token),
            ) from None
        except (URLError, TimeoutError, OSError) as error:
            raise JellyfinError(
                "Could not open the Jellyfin audio stream",
                kind="network",
            ) from error

    def iter_items(
        self,
        *,
        session: JellyfinSession,
        query: dict[str, str | int | bool],
        page_size: int = 200,
        cancelled: Callable[[], bool] | None = None,
    ) -> Iterator[dict[str, Any]]:
        if page_size < 1:
            raise ValueError("Page size must be positive")
        start_index = 0
        while True:
            if cancelled is not None and cancelled():
                raise CancelledError()
            page_query = {
                **query,
                "startIndex": start_index,
                "limit": page_size,
                "enableTotalRecordCount": True,
            }
            response = self.get_json(
                "/Items",
                session=session,
                query=page_query,
                cancelled=cancelled,
            )
            if not isinstance(response, dict) or not isinstance(response.get("Items"), list):
                raise JellyfinError("Jellyfin returned an invalid item page")
            items = response["Items"]
            if any(not isinstance(item, dict) for item in items):
                raise JellyfinError("Jellyfin item page contains invalid records")
            total = response.get("TotalRecordCount")
            if total is not None and (not isinstance(total, int) or total < 0):
                raise JellyfinError("Jellyfin returned an invalid item count")
            yield from items
            if not items or len(items) < page_size:
                break
            start_index += len(items)
            if total is not None and start_index >= total:
                break

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, str] | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> Any:
        return self._request_json(
            method, path, body=body, cancelled=cancelled
        )

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, str | int | bool] | None = None,
        body: dict[str, str] | None = None,
        token: str | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> Any:
        request_path = path
        if query:
            request_path = f"{path}?{urlencode(query)}"
        request = self._make_request(method, request_path, body=body, token=token)
        if cancelled is not None and cancelled():
            raise CancelledError()
        try:
            with _HTTP.open(request, timeout=self.timeout) as response:
                response_body = response.read()
                if cancelled is not None and cancelled():
                    raise CancelledError()
                return json.loads(response_body.decode("utf-8"))
        except HTTPError as error:
            sensitive_values = [
                str(value)
                for value in (body or {}).values()
                if isinstance(value, str)
            ]
            sensitive_values.extend(
                str(value)
                for value in (query or {}).values()
                if isinstance(value, str) and len(value) >= 8
            )
            if token:
                sensitive_values.append(token)
            operation = (
                "authentication"
                if path.rstrip("/").casefold() == "/users/authenticatebyname"
                else "request"
            )
            raise self._http_error(
                error, operation, sensitive_values=tuple(sensitive_values)
            ) from None
        except (URLError, TimeoutError, OSError) as error:
            raise JellyfinError(
                "Could not reach the Jellyfin server",
                kind="network",
            ) from error
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise JellyfinError("Jellyfin returned invalid JSON") from error

    def _request_bytes(
        self,
        path: str,
        *,
        token: str | None = None,
        max_bytes: int,
        sensitive_values: tuple[str, ...] = (),
    ) -> bytes:
        request = self._make_request("GET", path, token=token, accept="*/*")
        try:
            with _HTTP.open(request, timeout=self.timeout) as response:
                content = response.read(max_bytes + 1)
        except HTTPError as error:
            raise self._http_error(
                error,
                "artwork request",
                sensitive_values=(*sensitive_values, *((token,) if token else ())),
            ) from None
        except (URLError, TimeoutError, OSError) as error:
            raise JellyfinError(
                "Could not retrieve artwork from Jellyfin",
                kind="network",
            ) from error
        if len(content) > max_bytes:
            raise JellyfinError("Jellyfin artwork exceeded the size limit")
        return content

    def _make_request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, str] | None = None,
        token: str | None = None,
        accept: str = "application/json",
        extra_headers: dict[str, str] | None = None,
    ) -> Request:
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Accept": accept}
        if data is not None:
            headers["Content-Type"] = "application/json"
        authorization = [
            ("Client", "Ituna"),
            ("Device", "Linux"),
            ("DeviceId", self.device_id),
            ("Version", __version__),
        ]
        if token is not None:
            authorization.append(("Token", token))
        headers["Authorization"] = "MediaBrowser " + ", ".join(
            f'{key}="{quote(value, safe="")}"' for key, value in authorization
        )
        headers.update(extra_headers or {})
        return Request(f"{self.server_url}{path}", data=data, headers=headers, method=method)

    @classmethod
    def _http_error(
        cls,
        error: HTTPError,
        operation: str,
        *,
        sensitive_values: tuple[str, ...] = (),
    ) -> JellyfinError:
        status_code = error.code
        server_message = cls._read_server_message(error, sensitive_values)
        response_source = cls._response_source(error, server_message)
        error.close()
        if response_source is not None and status_code == 403:
            _LOGGER.warning(
                "Jellyfin %s returned HTTP %d from a probable proxy or WAF",
                operation,
                status_code,
            )
            message = (
                "Una protección del servidor o proxy inverso bloqueó la petición "
                f"(HTTP {status_code}). Ituna usa la API oficial y no intentará "
                "eludir esa regla. Comprueba la ruta pública de Jellyfin y la "
                "configuración/allowlist del proxy."
            )
        elif server_message:
            _LOGGER.warning(
                "Jellyfin %s returned HTTP %d: %s",
                operation,
                status_code,
                server_message,
            )
            message = (
                f"Jellyfin rejected the {operation} (HTTP {status_code}): "
                f"{server_message}"
            )
        else:
            _LOGGER.warning(
                "Jellyfin %s returned HTTP %d without a safe error message",
                operation,
                status_code,
            )
            message = f"Jellyfin rejected the {operation} (HTTP {status_code})"
        return JellyfinError(
            message,
            status_code=status_code,
            server_message=server_message,
            response_source=response_source,
            kind=(
                "auth"
                if status_code == 401
                else "proxy"
                if status_code == 403 and response_source
                else "permission"
                if status_code == 403
                else "http"
            ),
        )

    @staticmethod
    def _response_source(
        error: HTTPError, server_message: str | None
    ) -> str | None:
        headers = error.headers
        server = headers.get("Server", "").casefold() if headers else ""
        content_type = (
            headers.get("Content-Type", "").casefold() if headers else ""
        )
        has_cloudflare_header = bool(
            headers
            and any(key.casefold() in {"cf-ray", "cf-mitigated"} for key in headers)
        )
        message = (server_message or "").casefold()
        signature_block = "blocked access based on your browser's signature" in message
        if has_cloudflare_header or "cloudflare" in server:
            return "Cloudflare/WAF"
        if signature_block or (
            error.code == 403
            and "text/html" in content_type
            and "jellyfin" not in server
        ):
            return "probable reverse proxy/WAF"
        return None

    @staticmethod
    def _read_server_message(
        error: HTTPError, sensitive_values: tuple[str, ...]
    ) -> str | None:
        message = error.headers.get("Message") if error.headers is not None else None
        try:
            body = error.read(_ERROR_BODY_MAX_BYTES + 1)
        except OSError:
            body = b""
        if len(body) <= _ERROR_BODY_MAX_BYTES:
            try:
                payload = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                payload = None
            if isinstance(payload, dict):
                for key in ("Message", "message", "detail", "title"):
                    value = payload.get(key)
                    if isinstance(value, str) and value.strip():
                        message = value
                        break
        if not isinstance(message, str):
            return None
        message = "".join(character for character in message if character.isprintable())
        for value in sorted(
            {item for item in sensitive_values if item},
            key=len,
            reverse=True,
        ):
            message = re.sub(re.escape(value), "[redacted]", message, flags=re.IGNORECASE)
        message = re.sub(
            r"(?i)\b(password|passwd|pw|token|api[_ -]?key)\s*[:=]\s*[^,\s;]+",
            r"\1=[redacted]",
            message,
        )
        message = message.strip()
        return message[:512] or None


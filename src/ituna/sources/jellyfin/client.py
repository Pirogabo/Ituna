from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.client import HTTPResponse
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ituna import __version__


class _RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


_HTTP = build_opener(_RejectRedirects())
_IMAGE_MAX_BYTES = 16 * 1024 * 1024


class JellyfinError(Exception):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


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


class JellyfinClient:
    source_id = "jellyfin"

    def __init__(self, server_url: str, *, timeout: float = 8.0) -> None:
        self.server_url = self._normalize_server_url(server_url)
        if timeout <= 0:
            raise ValueError("Timeout must be positive")
        self.timeout = timeout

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
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", ""))

    def test_connection(self) -> PublicServerInfo:
        payload = self._request("GET", "/System/Info/Public")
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

    def authenticate(self, username: str, password: str) -> JellyfinSession:
        if not username.strip() or not password:
            raise ValueError("Username and password are required")
        server = self.test_connection()
        payload = self._request(
            "POST",
            "/Users/AuthenticateByName",
            body={"Username": username, "Pw": password},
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
        return JellyfinSession(user_id, authenticated_name, server, access_token)

    def get_json(
        self,
        path: str,
        *,
        session: JellyfinSession,
        query: dict[str, str | int | bool] | None = None,
    ) -> Any:
        return self._request_json("GET", path, query=query, token=session.access_token)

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
        )

    def download_item(
        self,
        item_id: str,
        destination: Path,
        *,
        session: JellyfinSession,
    ) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        request = self._make_request(
            "GET",
            f"/Items/{quote(item_id, safe='')}/Download",
            token=session.access_token,
        )
        try:
            with _HTTP.open(request, timeout=self.timeout) as response:
                with destination.open("wb") as target:
                    while chunk := response.read(1024 * 1024):
                        target.write(chunk)
        except HTTPError as error:
            error.close()
            raise JellyfinError(
                f"Jellyfin rejected the download (HTTP {error.code})",
                status_code=error.code,
            ) from None
        except (URLError, TimeoutError, OSError) as error:
            raise JellyfinError("Could not download media from Jellyfin") from error

    def iter_items(
        self,
        *,
        session: JellyfinSession,
        query: dict[str, str | int | bool],
        page_size: int = 200,
    ) -> Iterator[dict[str, Any]]:
        if page_size < 1:
            raise ValueError("Page size must be positive")
        start_index = 0
        while True:
            page_query = {
                **query,
                "startIndex": start_index,
                "limit": page_size,
                "enableTotalRecordCount": True,
            }
            response = self.get_json("/Items", session=session, query=page_query)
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
    ) -> Any:
        return self._request_json(method, path, body=body)

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, str | int | bool] | None = None,
        body: dict[str, str] | None = None,
        token: str | None = None,
    ) -> Any:
        request_path = path
        if query:
            request_path = f"{path}?{urlencode(query)}"
        request = self._make_request(method, request_path, body=body, token=token)
        try:
            with _HTTP.open(request, timeout=self.timeout) as response:
                return self._decode_response(response)
        except HTTPError as error:
            error.close()
            raise JellyfinError(
                f"Jellyfin rejected the request (HTTP {error.code})",
                status_code=error.code,
            ) from None
        except (URLError, TimeoutError, OSError) as error:
            raise JellyfinError("Could not reach the Jellyfin server") from error
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise JellyfinError("Jellyfin returned invalid JSON") from error

    def _request_bytes(
        self,
        path: str,
        *,
        token: str | None = None,
        max_bytes: int,
    ) -> bytes:
        request = self._make_request("GET", path, token=token)
        try:
            with _HTTP.open(request, timeout=self.timeout) as response:
                content = response.read(max_bytes + 1)
        except HTTPError as error:
            error.close()
            raise JellyfinError(
                f"Jellyfin rejected the image request (HTTP {error.code})",
                status_code=error.code,
            ) from None
        except (URLError, TimeoutError, OSError) as error:
            raise JellyfinError("Could not retrieve artwork from Jellyfin") from error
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
    ) -> Request:
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-Emby-Authorization": (
                'MediaBrowser Client="Ituna", Device="Linux", '
                f'DeviceId="ituna-linux", Version="{__version__}"'
            ),
        }
        if token is not None:
            headers["X-Emby-Token"] = token
        return Request(f"{self.server_url}{path}", data=data, headers=headers, method=method)

    @staticmethod
    def _decode_response(response: HTTPResponse) -> Any:
        return json.loads(response.read().decode("utf-8"))


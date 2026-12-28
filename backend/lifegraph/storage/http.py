"""Small injectable HTTP transport used by cloud storage adapters."""
from __future__ import annotations

from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .base import StorageUnavailable


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: dict[str, str]
    body: bytes


class UrllibTransport:
    """Standard-library HTTP transport; no third-party dependency is required."""

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 30.0,
    ) -> HttpResponse:
        request = Request(url, data=body, headers=headers or {}, method=method.upper())
        try:
            with urlopen(request, timeout=timeout) as response:
                return HttpResponse(
                    int(response.status),
                    {str(k).lower(): str(v) for k, v in response.headers.items()},
                    response.read(),
                )
        except HTTPError as exc:
            try:
                payload = exc.read()
            finally:
                exc.close()
            return HttpResponse(
                int(exc.code),
                {str(k).lower(): str(v) for k, v in exc.headers.items()},
                payload,
            )
        except (URLError, TimeoutError, OSError) as exc:
            raise StorageUnavailable("Не удалось связаться с облачным хранилищем.") from exc

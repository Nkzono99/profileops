"""Small HTTP client: timeouts, retries with backoff, per-host rate limiting."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .. import __version__


class HttpError(RuntimeError):
    def __init__(self, url: str, status: int | None, message: str):
        super().__init__(f"{url}: {status or ''} {message}".strip())
        self.url = url
        self.status = status


class Http:
    def __init__(self, timeout: float = 30, retries: int = 3, min_interval: float = 1.0,
                 contact_email: str = "", token: str | None = None):
        self.timeout = timeout
        self.retries = retries
        self.min_interval = min_interval
        self.contact_email = contact_email
        self.token = token
        self._last: dict[str, float] = {}

    @classmethod
    def from_config(cls, cfg: dict[str, Any], token: str | None = None) -> Http:
        h = cfg.get("http", {})
        return cls(h.get("timeout", 30), h.get("retries", 3), h.get("min_interval", 1.0),
                   h.get("contact_email", ""), token)

    def _headers(self, url: str, extra: dict[str, str] | None) -> dict[str, str]:
        ua = f"profileops/{__version__} (+https://github.com/Nkzono99/profileops)"
        if self.contact_email:
            ua += f" mailto:{self.contact_email}"
        h = {"User-Agent": ua, "Accept": "application/json"}
        if self.token and urllib.parse.urlparse(url).hostname == "api.github.com":
            h["Authorization"] = f"Bearer {self.token}"
        h.update(extra or {})
        return h

    def _throttle(self, url: str) -> None:
        host = urllib.parse.urlparse(url).hostname or ""
        wait = self._last.get(host, 0) + self.min_interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last[host] = time.monotonic()

    def get_json(self, url: str, headers: dict[str, str] | None = None) -> Any:
        last_err: Exception | None = None
        for attempt in range(self.retries + 1):
            self._throttle(url)
            req = urllib.request.Request(url, headers=self._headers(url, headers))
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 504) and attempt < self.retries:
                    retry_after = e.headers.get("Retry-After")
                    time.sleep(float(retry_after) if retry_after and retry_after.isdigit() else 2 ** attempt)
                    last_err = e
                    continue
                raise HttpError(url, e.code, e.reason) from e
            except (urllib.error.URLError, TimeoutError) as e:
                last_err = e
                if attempt < self.retries:
                    time.sleep(2 ** attempt)
                    continue
                raise HttpError(url, None, str(e)) from e
        raise HttpError(url, None, str(last_err))

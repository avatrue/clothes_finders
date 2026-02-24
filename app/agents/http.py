from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse, parse_qs
from urllib.request import Request, urlopen

from app.config import settings


def fetch_text(url: str, headers: dict[str, str] | None = None) -> str:
    req = Request(url=url, headers=headers or {})
    try:
        with urlopen(req, timeout=settings.request_timeout_seconds) as resp:
            return resp.read().decode("utf-8", errors="ignore")
    except HTTPError as exc:  # pragma: no cover - network variability
        body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"HTTP {exc.code} for {url}: {body[:240]}") from exc
    except URLError as exc:  # pragma: no cover - network variability
        raise RuntimeError(f"Network error for {url}: {exc}") from exc


def fetch_json(url: str, headers: dict[str, str] | None = None) -> dict:
    return json.loads(fetch_text(url, headers=headers))


def merge_query_params(url: str, extra: dict[str, str]) -> str:
    parsed = urlparse(url)
    q = parse_qs(parsed.query)
    for k, v in extra.items():
        q[k] = [v]
    encoded = urlencode({k: v[0] for k, v in q.items()}, doseq=False)
    return parsed._replace(query=encoded).geturl()

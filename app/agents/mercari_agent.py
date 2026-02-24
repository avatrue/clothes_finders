from __future__ import annotations

import json
import re
from http.cookiejar import CookieJar
from urllib.parse import quote
from urllib.request import HTTPCookieProcessor, Request, build_opener

from app.agents.base import ScrapedItem
from app.agents.http import fetch_text
from app.agents.time_utils import parse_unix_timestamp
from app.config import settings


class MercariAgent:
    source = "mercari"

    def fetch(self, query: str, search_url: str | None, max_items: int) -> list[ScrapedItem]:
        url = search_url or (
            "https://jp.mercari.com/search?"
            f"keyword={quote(query)}&sort=created_time&order=desc"
        )
        html = self._fetch_crawler_html(url)

        payload = _extract_next_data_json(html)
        try:
            items_blob = _extract_items_blob(payload)
        except RuntimeError:
            # Some responses omit swrData unless cookies are primed first.
            html = self._fetch_with_cookie_warmup(url)
            payload = _extract_next_data_json(html)
            items_blob = _extract_items_blob(payload)

        items: list[ScrapedItem] = []
        for row in items_blob[:max_items]:
            item_id = str(row.get("id", "")).strip()
            if not item_id:
                continue

            listed_at = parse_unix_timestamp(row.get("updated")) or parse_unix_timestamp(row.get("created"))
            thumbnails = row.get("thumbnails") or []
            image_url = thumbnails[0] if thumbnails and isinstance(thumbnails[0], str) else None
            status = str(row.get("status", "")).strip().upper()
            sold_out = status not in {"", "ITEM_STATUS_ON_SALE", "ON_SALE"}

            items.append(
                ScrapedItem(
                    external_id=item_id,
                    title=str(row.get("name", "")).strip() or "(no title)",
                    price=_to_int(row.get("price")),
                    currency="JPY",
                    url=f"https://jp.mercari.com/item/{item_id}",
                    image_url=image_url,
                    listed_at=listed_at,
                    raw=row,
                    sold_out=sold_out,
                )
            )
        return items

    def _fetch_crawler_html(self, url: str) -> str:
        try:
            return fetch_text(url, headers=_crawler_headers())
        except RuntimeError as exc:
            message = str(exc)
            if "HTTP 429" in message or "HTTP 403" in message:
                return self._fetch_with_cookie_warmup(url)
            raise

    def _fetch_with_cookie_warmup(self, url: str) -> str:
        jar = CookieJar()
        opener = build_opener(HTTPCookieProcessor(jar))

        # Step 1: normal browser request to get Cloudflare/session cookies.
        warmup = Request(url=url, headers=_browser_headers())
        with opener.open(warmup, timeout=settings.request_timeout_seconds):
            pass

        # Step 2: crawler request to force SSR payload with swrData items.
        crawler = Request(url=url, headers=_crawler_headers())
        with opener.open(crawler, timeout=settings.request_timeout_seconds) as resp:
            return resp.read().decode("utf-8", errors="ignore")


def _browser_headers() -> dict[str, str]:
    return {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }


def _crawler_headers() -> dict[str, str]:
    return {
        # Web-crawler HTML contains hydrated swrData with actual items.
        "User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
        "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }


def _extract_next_data_json(html: str) -> dict:
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        raise RuntimeError("Mercari __NEXT_DATA__ block not found")
    return json.loads(m.group(1))


def _extract_items_blob(next_data: dict) -> list[dict]:
    page_props = next_data.get("props", {}).get("pageProps", {})
    swr_data = page_props.get("swrData")
    if not isinstance(swr_data, dict):
        raise RuntimeError("Mercari swrData payload not found")

    for value in swr_data.values():
        if isinstance(value, dict) and isinstance(value.get("items"), list):
            return value["items"]

    raise RuntimeError("Mercari items array not found inside swrData")


def _to_int(value: object) -> int | None:
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        digits = value.replace(",", "").strip()
        if digits.isdigit():
            return int(digits)
    return None

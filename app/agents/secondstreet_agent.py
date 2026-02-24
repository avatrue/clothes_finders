from __future__ import annotations

import json
import re
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup

from app.agents.base import ScrapedItem
from app.agents.http import fetch_text
from app.agents.time_utils import parse_iso_datetime


class SecondStreetAgent:
    source = "secondstreet"

    def fetch(self, query: str, search_url: str | None, max_items: int) -> list[ScrapedItem]:
        url = search_url or f"https://www.2ndstreet.jp/search?keyword={quote(query)}"
        errors: list[str] = []

        try:
            html = fetch_text(
                url,
                headers={
                    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
                    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
                },
            )
            if not _looks_blocked(html):
                parsed = self._parse_from_html(url, html, max_items)
                if parsed:
                    return parsed
        except RuntimeError as exc:
            errors.append(str(exc))

        # Fallback 1: Playwright real-browser rendering.
        try:
            rendered = self._fetch_with_playwright(url)
            if rendered and not _looks_blocked(rendered):
                parsed = self._parse_from_html(url, rendered, max_items)
                if parsed:
                    return parsed
                errors.append("playwright loaded page but no product cards were detected")
            else:
                errors.append("playwright still received access denied")
        except RuntimeError as exc:
            errors.append(str(exc))

        # Fallback 2: remote HTML proxy for blocked regions.
        try:
            markdown = self._fetch_with_jina_proxy(url)
            parsed = self._parse_markdown_proxy(markdown, max_items)
            if parsed:
                return parsed
            errors.append("jina proxy response did not include product links")
        except RuntimeError as exc:
            errors.append(str(exc))

        joined = " | ".join(errors[-3:])
        raise RuntimeError(
            "2ndstreet collection failed due to access control. "
            f"Tried direct HTTP, Playwright browser, and proxy fallback: {joined}"
        )

    def _parse_from_html(self, base_url: str, html: str, max_items: int) -> list[ScrapedItem]:
        items = self._parse_json_ld(base_url, html, max_items)
        if items:
            return items
        return self._parse_html_fallback(base_url, html, max_items)

    def _parse_json_ld(self, base_url: str, html: str, max_items: int) -> list[ScrapedItem]:
        soup = BeautifulSoup(html, "html.parser")
        out: list[ScrapedItem] = []
        for script in soup.find_all("script", {"type": "application/ld+json"}):
            raw = script.string or script.text or ""
            raw = raw.strip()
            if not raw:
                continue
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue

            elements = []
            if isinstance(data, dict) and data.get("@type") == "ItemList":
                elements = data.get("itemListElement") or []
            elif isinstance(data, list):
                for part in data:
                    if isinstance(part, dict) and part.get("@type") == "ItemList":
                        elements.extend(part.get("itemListElement") or [])

            for elem in elements:
                item = elem.get("item") if isinstance(elem, dict) else None
                if not isinstance(item, dict):
                    continue
                item_url = item.get("url")
                if not item_url:
                    continue
                item_url = urljoin(base_url, str(item_url))
                external_id = _extract_external_id(item_url)
                if not external_id:
                    continue

                offers = item.get("offers") if isinstance(item.get("offers"), dict) else {}
                out.append(
                    ScrapedItem(
                        external_id=external_id,
                        title=str(item.get("name", "")).strip() or "(no title)",
                        price=_to_int(offers.get("price")),
                        currency=str(offers.get("priceCurrency", "JPY")),
                        url=item_url,
                        image_url=item.get("image") if isinstance(item.get("image"), str) else None,
                        listed_at=parse_iso_datetime(item.get("dateModified"))
                        or parse_iso_datetime(item.get("datePublished")),
                        raw=item,
                    )
                )
                if len(out) >= max_items:
                    return out
        return out

    def _parse_html_fallback(self, base_url: str, html: str, max_items: int) -> list[ScrapedItem]:
        soup = BeautifulSoup(html, "html.parser")
        out: list[ScrapedItem] = []
        seen: set[str] = set()

        for a in soup.find_all("a", href=True):
            href = str(a.get("href", ""))
            if not href:
                continue
            if not any(marker in href for marker in ("/goods/", "/item/", "/product/", "/ec/")):
                continue

            url = urljoin(base_url, href)
            external_id = _extract_external_id(url)
            if not external_id or external_id in seen:
                continue
            seen.add(external_id)

            title = (a.get("title") or a.get_text(" ", strip=True) or "").strip()
            if not title:
                continue

            img = a.find("img")
            image_url = None
            if img:
                image_url = img.get("src") or img.get("data-src")
                if isinstance(image_url, str):
                    image_url = urljoin(base_url, image_url)

            block_text = a.get_text(" ", strip=True)
            price = _extract_price(block_text)

            out.append(
                ScrapedItem(
                    external_id=external_id,
                    title=title,
                    price=price,
                    currency="JPY",
                    url=url,
                    image_url=image_url,
                    listed_at=None,
                    raw={"snippet": block_text[:300]},
                )
            )
            if len(out) >= max_items:
                break

        if not out:
            raise RuntimeError("2ndstreet parser could not find any product cards")
        return out

    def _fetch_with_playwright(self, url: str) -> str:
        try:
            from playwright.sync_api import sync_playwright
        except Exception as exc:
            raise RuntimeError("playwright runtime unavailable for 2ndstreet fallback") from exc

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    page = browser.new_page(locale="ja-JP", timezone_id="Asia/Tokyo")
                    page.goto(url, wait_until="domcontentloaded", timeout=60000)
                    page.wait_for_timeout(3500)
                    return page.content()
                finally:
                    browser.close()
        except Exception as exc:
            raise RuntimeError(f"playwright fallback failed: {exc}") from exc

    def _fetch_with_jina_proxy(self, url: str) -> str:
        proxy_url = f"https://r.jina.ai/http://{url.removeprefix('https://').removeprefix('http://')}"
        return fetch_text(
            proxy_url,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
            },
        )

    def _parse_markdown_proxy(self, markdown: str, max_items: int) -> list[ScrapedItem]:
        out: list[ScrapedItem] = []
        seen: set[str] = set()

        link_pattern = re.compile(r"\[(?P<title>[^\]]+)\]\((?P<url>https?://www\.2ndstreet\.jp/[^\)]+)\)")
        for m in link_pattern.finditer(markdown):
            url = m.group("url")
            if "/goods/" not in url and "/ec/" not in url and "/item/" not in url:
                continue
            external_id = _extract_external_id(url)
            if not external_id or external_id in seen:
                continue
            seen.add(external_id)
            title = m.group("title").strip() or "(no title)"
            snippet = markdown[max(0, m.start() - 140): m.end() + 140]
            out.append(
                ScrapedItem(
                    external_id=external_id,
                    title=title,
                    price=_extract_price(snippet),
                    currency="JPY",
                    url=url,
                    image_url=None,
                    listed_at=None,
                    raw={"proxy": "jina.ai", "snippet": snippet[:400]},
                )
            )
            if len(out) >= max_items:
                break

        return out


def _extract_external_id(url: str) -> str | None:
    m = re.search(r"([A-Za-z0-9]{8,})", url)
    return m.group(1) if m else None


def _to_int(value: object) -> int | None:
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        cleaned = value.replace(",", "").replace("¥", "").strip()
        if cleaned.isdigit():
            return int(cleaned)
    return None


def _extract_price(text: str) -> int | None:
    m = re.search(r"(?:¥|JPY)?\s*([0-9][0-9,]{2,})", text)
    if not m:
        return None
    digits = m.group(1).replace(",", "")
    return int(digits) if digits.isdigit() else None


def _looks_blocked(html: str) -> bool:
    head = html[:6000]
    lowered = head.lower()
    return "access denied" in lowered or "you don't have permission" in lowered

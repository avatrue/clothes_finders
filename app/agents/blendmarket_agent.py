from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from app.agents.base import ScrapedItem
from app.agents.http import fetch_text


_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
}
_SOLD_OUT_MARKERS = ("sold out", "soldout", "품절", "매진", "在庫切れ", "売り切れ", "完売")


class BlendMarketAgent:
    source = "blendmarket"
    default_url = "https://blendmarket.base.shop/categories/6604560"

    def fetch(self, query: str, search_url: str | None, max_items: int) -> list[ScrapedItem]:
        url = search_url or self.default_url
        html = fetch_text(url, headers=_BROWSER_HEADERS)
        if "一定時間内のリクエスト制限に達しました" in html:
            # Retry once through text mirror when direct access is temporarily rate-limited.
            proxy_url = f"https://r.jina.ai/http://{url.removeprefix('https://').removeprefix('http://')}"
            html = fetch_text(proxy_url, headers=_BROWSER_HEADERS)

        soup = BeautifulSoup(html, "html.parser")
        out: list[ScrapedItem] = []
        seen: set[str] = set()

        for li in soup.select("ul#itemList li"):
            a = li.select_one('a.js-anchor[href*="/items/"], a[href*="/items/"]')
            if a is None:
                continue

            href = str(a.get("href") or "").strip()
            item_url = urljoin(url, href)
            m_id = re.search(r"/items/(\d+)", item_url)
            if not m_id:
                continue
            external_id = m_id.group(1)
            if external_id in seen:
                continue

            title_node = li.select_one('[class*="itemTitleText"]')
            title = title_node.get_text(" ", strip=True) if title_node is not None else ""
            if not title:
                title = a.get_text(" ", strip=True)
            if not title:
                title = "(no title)"

            if not _matches_query(query, title):
                continue

            price_node = li.select_one('[class*="itemPrice"] [class*="price"], [class*="price"]')
            price = _extract_price(price_node.get_text(" ", strip=True) if price_node is not None else "")

            img = li.select_one("img")
            image_url = None
            if img is not None:
                raw_image = str(img.get("src") or img.get("data-src1280") or img.get("data-src") or "").strip()
                image_url = urljoin(url, raw_image) if raw_image else None

            sold_out = _extract_sold_out(li)
            out.append(
                ScrapedItem(
                    external_id=external_id,
                    title=title,
                    price=price,
                    currency="JPY",
                    url=item_url.split("?", 1)[0],
                    image_url=image_url,
                    listed_at=None,
                    raw={"href": href},
                    sold_out=sold_out,
                )
            )
            seen.add(external_id)
            if len(out) >= max_items:
                break

        return out


def _extract_price(text: str) -> int | None:
    m = re.search(r"([0-9][0-9,]{2,})", text.replace("¥", " "))
    if not m:
        return None
    digits = m.group(1).replace(",", "")
    return int(digits) if digits.isdigit() else None


def _matches_query(query: str, title: str) -> bool:
    normalized_query = _normalize_text(query)
    if not normalized_query:
        return True
    tokens = [token for token in normalized_query.split() if token]
    if not tokens:
        return True
    haystack = _normalize_text(title)
    return all(token in haystack for token in tokens)


def _extract_sold_out(node) -> bool | None:
    text = node.get_text(" ", strip=True).lower()
    if any(marker in text for marker in _SOLD_OUT_MARKERS):
        return True

    html = str(node).lower()
    if "soldout" in html or "sold-out" in html:
        return True

    return False


def _normalize_text(value: str) -> str:
    text = (value or "").lower()
    text = re.sub(r"[^\w\s\u3131-\u318e\uac00-\ud7a3]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text

from __future__ import annotations

import re
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup

from app.agents.base import ScrapedItem
from app.agents.http import fetch_text, merge_query_params


_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
}
_SOLD_OUT_MARKERS = ("sold out", "soldout", "품절", "매진", "재고없", "在庫切れ", "売り切れ", "完売")


class EmptyAgent:
    source = "empty"
    default_url = (
        "https://empty.seoul.kr/product/search.html?"
        f"keyword={quote('오스카 오우양')}"
    )

    def fetch(self, query: str, search_url: str | None, max_items: int) -> list[ScrapedItem]:
        url = search_url or merge_query_params(self.default_url, {"keyword": query})
        html = fetch_text(url, headers=_BROWSER_HEADERS)
        soup = BeautifulSoup(html, "html.parser")

        out: list[ScrapedItem] = []
        seen: set[str] = set()
        for li in soup.select('ul.prdList li[id^="anchorBoxId_"]'):
            href, title, image_url = _extract_basic_fields(li)
            if not href:
                continue

            full_url = urljoin(url, href)
            m_id = re.search(r"/([0-9]{3,})(?:/|$)", href)
            external_id = m_id.group(1) if m_id else full_url
            if external_id in seen:
                continue

            if not _matches_query(query, title):
                continue

            price = _extract_price(li)
            sold_out = _extract_sold_out(li)
            out.append(
                ScrapedItem(
                    external_id=external_id,
                    title=title or "(no title)",
                    price=price,
                    currency="KRW",
                    url=full_url,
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


def _extract_basic_fields(node) -> tuple[str | None, str, str | None]:
    link = node.select_one("strong.name a[href], div.thumbnail a[href], a[href]")
    href = str(link.get("href") or "").strip() if link is not None else ""
    href = href or None

    title_node = node.select_one("strong.name")
    title = title_node.get_text(" ", strip=True) if title_node is not None else ""
    if not title:
        img = node.select_one("div.thumbnail img, img")
        if img is not None:
            title = str(img.get("alt") or "").strip()

    image_url = None
    img = node.select_one("div.thumbnail img, img")
    if img is not None:
        raw_img = str(img.get("src") or img.get("data-src") or "").strip()
        image_url = raw_img or None

    return href, title, image_url


def _extract_price(node) -> int | None:
    discount_price = None
    base_price = None

    for row in node.select("div.description ul.spec li"):
        text = row.get_text(" ", strip=True)
        amount = _parse_won(text)
        if amount is None:
            continue
        if "할인판매가" in text and discount_price is None:
            discount_price = amount
        elif "판매가" in text and base_price is None:
            base_price = amount

    if discount_price is not None:
        return discount_price
    if base_price is not None:
        return base_price

    # Fallback: first KRW-like amount in card text.
    return _parse_won(node.get_text(" ", strip=True))


def _parse_won(text: str) -> int | None:
    m = re.search(r"([0-9][0-9,]{2,})\s*원", text)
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

    icon_span = node.select_one("div.thumbnail .icon span")
    icon_text = icon_span.get_text(" ", strip=True).lower() if icon_span is not None else ""
    if any(marker in icon_text for marker in _SOLD_OUT_MARKERS):
        return True

    html = str(node).lower()
    if "soldout" in html or "icon_soldout" in html:
        return True

    return False


def _normalize_text(value: str) -> str:
    text = (value or "").lower()
    text = re.sub(r"[^\w\s\u3131-\u318e\uac00-\ud7a3]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text

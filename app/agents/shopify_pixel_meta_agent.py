from __future__ import annotations

import json
import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from app.agents.base import ScrapedItem
from app.agents.http import fetch_text, merge_query_params


_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9,ja;q=0.8,ko;q=0.7",
}

_EVENTS_RE = re.compile(r'"events":"((?:\\.|[^"\\])*)"')
_META_RE = re.compile(r"var meta = (\{.*?\});", re.S)
_BOOST_FALLBACK_PRODUCTS_RE = re.compile(
    r"window\.boostSDFallback\s*=\s*\{[\s\S]*?products:\s*(\[[\s\S]*?\])\s*,\s*collection\s*:",
    re.S,
)
_CURRENCY_RE = re.compile(r"window\.ShopifyAnalytics\.meta\.currency\s*=\s*'([A-Z]{3})'")
_PRODUCT_PATH_RE = re.compile(r"/products/([^/?#]+)")
_SOLD_OUT_MARKERS = ("sold out", "soldout", "품절", "매진", "在庫切れ", "売り切れ", "完売")
_IN_STOCK_MARKERS = ("in stock", "재고 있음", "在庫あり", "available")
_CARD_CLASS_MARKERS = (
    "product-grid-item",
    "product-item",
    "product_card",
    "product-card",
    "productcard",
    "card-wrapper",
    "collection__item",
    "grid-product",
    "productblock",
    "product__item",
    "grid__item",
)


@dataclass(slots=True)
class CardInfo:
    url: str
    title: str | None
    image_url: str | None
    sold_out: bool | None


class ShopifyPixelMetaAgent:
    source = "shopify"
    default_url = ""
    query_param: str | None = None
    force_query_match = True

    def fetch(self, query: str, search_url: str | None, max_items: int) -> list[ScrapedItem]:
        target_url = self._build_url(query=query, search_url=search_url)
        html = fetch_text(target_url, headers=_BROWSER_HEADERS)
        origin = _origin(target_url)
        card_map = _extract_card_map(html=html, origin=origin)

        items = self._parse_from_pixel_events(
            html=html,
            origin=origin,
            query=query,
            card_map=card_map,
        )
        if not items:
            items = self._parse_from_meta(
                html=html,
                origin=origin,
                query=query,
                card_map=card_map,
            )
        if not items:
            items = self._parse_from_boost_fallback(
                html=html,
                origin=origin,
                query=query,
                card_map=card_map,
            )
        return items[:max_items]

    def _build_url(self, query: str, search_url: str | None) -> str:
        if search_url:
            return search_url
        if self.query_param:
            return merge_query_params(self.default_url, {self.query_param: query})
        return self.default_url

    def _parse_from_pixel_events(
        self,
        html: str,
        origin: str,
        query: str,
        card_map: dict[str, CardInfo],
    ) -> list[ScrapedItem]:
        events_payload = _extract_events_payload(html)
        if events_payload is None:
            return []

        try:
            events = json.loads(events_payload)
        except json.JSONDecodeError:
            return []

        out: list[ScrapedItem] = []
        seen: set[str] = set()
        for entry in events:
            if not (isinstance(entry, list) and len(entry) >= 2 and isinstance(entry[1], dict)):
                continue
            payload = entry[1]
            variants = _extract_product_variants(payload)
            for variant in variants:
                if not isinstance(variant, dict):
                    continue
                product = variant.get("product")
                product = product if isinstance(product, dict) else {}

                product_id = str(product.get("id") or variant.get("id") or "").strip()
                if not product_id or product_id in seen:
                    continue

                title = str(product.get("title") or "").strip()
                vendor = str(product.get("vendor") or "").strip()
                if self.force_query_match and not _matches_query(query, title=title, vendor=vendor):
                    continue

                price_info = variant.get("price")
                price_info = price_info if isinstance(price_info, dict) else {}
                price = _to_int(price_info.get("amount"))
                currency = str(price_info.get("currencyCode") or "").strip() or "JPY"

                raw_url = str(product.get("url") or "").strip()
                handle = _handle_from_url(raw_url)
                card = card_map.get(handle) if handle else None
                if raw_url:
                    item_url = _normalize_url(raw_url, origin).split("?", 1)[0]
                elif card is not None:
                    item_url = card.url
                elif handle:
                    item_url = f"{origin}/products/{handle}"
                else:
                    item_url = origin

                image = variant.get("image")
                image = image if isinstance(image, dict) else {}
                image_url = _normalize_url(str(image.get("src") or "").strip(), origin)
                if not image_url and card is not None:
                    image_url = card.image_url

                item_title = title or (card.title if card is not None and card.title else "(no title)")
                sold_out = _extract_sold_out_from_record(product=product, variant=variant)
                if sold_out is None and card is not None:
                    sold_out = card.sold_out
                out.append(
                    ScrapedItem(
                        external_id=product_id,
                        title=item_title,
                        price=price,
                        currency=currency,
                        url=item_url,
                        image_url=image_url,
                        listed_at=None,
                        raw={"variant": variant},
                        sold_out=sold_out,
                    )
                )
                seen.add(product_id)

        return out

    def _parse_from_meta(
        self,
        html: str,
        origin: str,
        query: str,
        card_map: dict[str, CardInfo],
    ) -> list[ScrapedItem]:
        m = _META_RE.search(html)
        if not m:
            return []

        try:
            payload = json.loads(m.group(1))
        except json.JSONDecodeError:
            return []

        products = payload.get("products")
        if not isinstance(products, list):
            return []

        currency = _extract_currency(html) or "JPY"
        out: list[ScrapedItem] = []
        seen: set[str] = set()
        for product in products:
            if not isinstance(product, dict):
                continue

            handle = str(product.get("handle") or "").strip()
            external_id = str(product.get("id") or handle or "").strip()
            if not external_id or external_id in seen:
                continue

            title, vendor, price, sold_out = _extract_meta_product_fields(product)
            if self.force_query_match and not _matches_query(query, title=title, vendor=vendor):
                continue

            card = card_map.get(handle) if handle else None
            item_url = card.url if card is not None else (f"{origin}/products/{handle}" if handle else origin)
            image_url = card.image_url if card is not None else None
            if card is not None and card.title and not title:
                title = card.title
            if sold_out is None and card is not None:
                sold_out = card.sold_out

            out.append(
                ScrapedItem(
                    external_id=external_id,
                    title=title or "(no title)",
                    price=price,
                    currency=currency,
                    url=item_url,
                    image_url=image_url,
                    listed_at=None,
                    raw=product,
                    sold_out=sold_out,
                )
            )
            seen.add(external_id)

        return out

    def _parse_from_boost_fallback(
        self,
        html: str,
        origin: str,
        query: str,
        card_map: dict[str, CardInfo],
    ) -> list[ScrapedItem]:
        payload = _extract_boost_products_payload(html)
        if payload is None:
            return []

        try:
            products = json.loads(payload)
        except json.JSONDecodeError:
            return []
        if not isinstance(products, list):
            return []

        currency = _extract_currency(html) or "JPY"
        out: list[ScrapedItem] = []
        seen: set[str] = set()
        for product in products:
            if not isinstance(product, dict):
                continue

            handle = str(product.get("handle") or "").strip()
            external_id = str(product.get("id") or handle or "").strip()
            if not external_id or external_id in seen:
                continue

            title, vendor, price, sold_out = _extract_meta_product_fields(product)
            fallback_title = str(product.get("title") or "").strip()
            if not title:
                title = fallback_title
            if not vendor:
                vendor = str(product.get("vendor") or "").strip()

            if self.force_query_match and not _matches_query(query, title=title or fallback_title, vendor=vendor):
                continue

            card = card_map.get(handle) if handle else None
            item_url = card.url if card is not None else (f"{origin}/products/{handle}" if handle else origin)
            image_url = card.image_url if card is not None else _extract_image_from_product(product, origin)
            if sold_out is None and card is not None:
                sold_out = card.sold_out

            out.append(
                ScrapedItem(
                    external_id=external_id,
                    title=title or "(no title)",
                    price=price,
                    currency=currency,
                    url=item_url,
                    image_url=image_url,
                    listed_at=None,
                    raw=product,
                    sold_out=sold_out,
                )
            )
            seen.add(external_id)

        return out


def _origin(url: str) -> str:
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        return "https://"
    return f"{parsed.scheme}://{parsed.netloc}"


def _normalize_url(value: str, origin: str) -> str | None:
    if not value:
        return None
    if value.startswith("//"):
        return f"https:{value}"
    return urljoin(origin, value)


def _extract_events_payload(html: str) -> str | None:
    m = _EVENTS_RE.search(html)
    if not m:
        return None
    escaped = m.group(1)
    try:
        decoded = json.loads(f'"{escaped}"')
    except json.JSONDecodeError:
        return None
    return decoded if isinstance(decoded, str) else None


def _extract_boost_products_payload(html: str) -> str | None:
    m = _BOOST_FALLBACK_PRODUCTS_RE.search(html)
    if not m:
        return None
    payload = m.group(1).strip()
    return payload if payload.startswith("[") else None


def _extract_product_variants(payload: dict) -> list[dict]:
    for key in ("searchResult", "collection"):
        block = payload.get(key)
        if not isinstance(block, dict):
            continue
        variants = block.get("productVariants")
        if isinstance(variants, list):
            return [row for row in variants if isinstance(row, dict)]
    return []


def _extract_currency(html: str) -> str | None:
    m = _CURRENCY_RE.search(html)
    if not m:
        return None
    code = m.group(1).strip().upper()
    return code if code else None


def _extract_meta_product_fields(product: dict) -> tuple[str, str, int | None, bool | None]:
    vendor = str(product.get("vendor") or "").strip()
    variants = product.get("variants")
    variants = variants if isinstance(variants, list) else []

    title = ""
    price = None
    sold_out = _extract_sold_out_from_record(product=product, variant=None)
    if variants and isinstance(variants[0], dict):
        first_variant = variants[0]
        title = str(first_variant.get("name") or "").strip()
        public_title = str(first_variant.get("public_title") or "").strip()
        if public_title and title.endswith(f" - {public_title}"):
            title = title[: -len(public_title) - 3].strip()
        minor_price = first_variant.get("price")
        if isinstance(minor_price, (int, float)):
            price = _minor_to_major(minor_price)
        elif isinstance(minor_price, str):
            cleaned = minor_price.replace(",", "").strip()
            if cleaned.isdigit():
                price = _minor_to_major(int(cleaned))
        variant_sold_out = _extract_sold_out_from_record(product=product, variant=first_variant)
        if variant_sold_out is not None:
            sold_out = variant_sold_out

    return title, vendor, price, sold_out


def _minor_to_major(value: int | float) -> int:
    return int(round(float(value) / 100.0))


def _to_int(value: object) -> int | None:
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(round(value))
    if isinstance(value, str):
        cleaned = value.replace(",", "").strip()
        if cleaned and cleaned.replace(".", "", 1).isdigit():
            return int(round(float(cleaned)))
    return None


def _extract_image_from_product(product: dict, origin: str) -> str | None:
    featured = str(product.get("featured_image") or "").strip()
    normalized = _normalize_url(featured, origin)
    if normalized:
        return normalized

    images = product.get("images")
    if isinstance(images, list):
        for image in images:
            if isinstance(image, str):
                normalized = _normalize_url(image.strip(), origin)
                if normalized:
                    return normalized
    return None


def _extract_card_map(html: str, origin: str) -> dict[str, CardInfo]:
    soup = BeautifulSoup(html, "html.parser")
    out: dict[str, CardInfo] = {}

    for a in soup.select('a[href*="/products/"]'):
        href = str(a.get("href") or "").strip()
        handle = _handle_from_url(href)
        if not handle or handle in out:
            continue

        url = _normalize_url(href, origin)
        if not url:
            continue
        url = url.split("?", 1)[0]

        img = a.find("img")
        image_url = None
        title = None
        if img is not None:
            image_url = _normalize_url(str(img.get("src") or img.get("data-src") or "").strip(), origin)
            alt = str(img.get("alt") or "").strip()
            if alt:
                title = alt

        if not title:
            candidate = str(a.get("title") or "").strip() or a.get_text(" ", strip=True)
            title = candidate or None

        out[handle] = CardInfo(
            url=url,
            title=title,
            image_url=image_url,
            sold_out=_extract_sold_out_from_card_node(a),
        )

    return out


def _handle_from_url(url: str) -> str | None:
    m = _PRODUCT_PATH_RE.search(url)
    return m.group(1).strip() if m else None


def _matches_query(query: str, title: str, vendor: str) -> bool:
    normalized_query = _normalize_text(query)
    if not normalized_query:
        return True

    tokens = [token for token in normalized_query.split() if token]
    if not tokens:
        return True

    haystack = _normalize_text(f"{title} {vendor}")
    return all(token in haystack for token in tokens)


def _normalize_text(value: str) -> str:
    text = (value or "").lower()
    text = re.sub(r"[^\w\s\u3131-\u318e\uac00-\ud7a3]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _extract_sold_out_from_record(product: dict, variant: dict | None) -> bool | None:
    if variant is not None:
        status = _flag_to_sold_out(variant)
        if status is not None:
            return status
    return _flag_to_sold_out(product)


def _flag_to_sold_out(payload: dict) -> bool | None:
    sold_value = payload.get("soldOut")
    if isinstance(sold_value, bool):
        return sold_value

    sold_value = payload.get("isSoldOut")
    if isinstance(sold_value, bool):
        return sold_value

    available = payload.get("availableForSale")
    if isinstance(available, bool):
        return not available

    available = payload.get("available")
    if isinstance(available, bool):
        return not available

    return None


def _extract_sold_out_from_card_node(anchor) -> bool | None:
    node = _find_card_container(anchor)

    text = node.get_text(" ", strip=True) if hasattr(node, "get_text") else ""
    status = _sold_out_from_text(text)
    if status is not None:
        return status

    html = str(node).lower()
    if "sticker--sold" in html or "soldout" in html:
        return True
    return False


def _find_card_container(anchor):
    node = anchor
    while node is not None:
        if _is_card_container_node(node):
            return node
        node = getattr(node, "parent", None)
    return anchor


def _is_card_container_node(node) -> bool:
    name = getattr(node, "name", None)
    if name in {"li", "article"}:
        return True
    if name not in {"div", "section"}:
        return False

    if hasattr(node, "has_attr") and (
        node.has_attr("data-product-id")
        or node.has_attr("data-product-handle")
        or node.has_attr("data-product")
    ):
        return True

    classes = node.get("class") if hasattr(node, "get") else None
    if not isinstance(classes, list):
        return False

    lowered = " ".join(str(cls).lower() for cls in classes)
    return any(marker in lowered for marker in _CARD_CLASS_MARKERS)


def _sold_out_from_text(value: str) -> bool | None:
    lowered = (value or "").lower()
    if not lowered:
        return None
    if any(marker in lowered for marker in _SOLD_OUT_MARKERS):
        return True
    if any(marker in lowered for marker in _IN_STOCK_MARKERS):
        return False
    return None

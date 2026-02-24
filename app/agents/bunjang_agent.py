from __future__ import annotations

from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from app.agents.base import ScrapedItem
from app.agents.http import fetch_json
from app.agents.time_utils import parse_unix_timestamp
from app.config import settings


class BunjangAgent:
    source = "bunjang"
    api_url = "https://api.bunjang.co.kr/api/1/find_v2.json"

    def fetch(self, query: str, search_url: str | None, max_items: int) -> list[ScrapedItem]:
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(hours=settings.bunjang_recent_hours)

        params = {
            "q": query,
            "order": "date",
            "n": str(max_items),
            "stat_device": "w",
            "version": "4",
        }
        url = f"{self.api_url}?{urlencode(params)}"
        data = fetch_json(url, headers={"User-Agent": "Mozilla/5.0"})

        items: list[ScrapedItem] = []
        for row in data.get("list", [])[:max_items]:
            pid = str(row.get("pid", "")).strip()
            if not pid:
                continue

            price = _to_int(row.get("price"))
            listed_at = parse_unix_timestamp(row.get("update_time"))
            if settings.bunjang_recent_hours > 0:
                if listed_at is None or listed_at < cutoff:
                    continue
            image_url = row.get("product_image")
            if isinstance(image_url, str):
                image_url = image_url.replace("{res}", "640")

            items.append(
                ScrapedItem(
                    external_id=pid,
                    title=str(row.get("name", "")).strip() or "(no title)",
                    price=price,
                    currency="KRW",
                    url=row.get("outlink_url") or f"https://m.bunjang.co.kr/products/{pid}",
                    image_url=image_url,
                    listed_at=listed_at,
                    raw=row,
                    sold_out=str(row.get("status", "")).strip() not in {"", "0"},
                )
            )
        return items


def _to_int(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        digits = value.replace(",", "").strip()
        if digits.isdigit():
            return int(digits)
    return None
